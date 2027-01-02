import { NextRequest, NextResponse } from "next/server";
import { ADMIN_SESSION_COOKIE, verifyAdminToken } from "@/lib/admin-session";
import {
  DEV_AUTOLOGIN_COOKIE_OPTIONS,
  isDevAutologinRequest,
  isDevTailscaleAutologinRequest,
  mintDevAdminToken,
  safeNextPath,
} from "@/lib/dev-autologin";

function clearLegacyAdminCookie(response: NextResponse): NextResponse {
  response.cookies.delete("admin_token");
  return response;
}

// Local development only (see lib/dev-autologin.ts): a direct localhost page
// request with no session gets a dev admin session cookie. On /login the user
// is sent on to the page they asked for.
async function devAutologinResponse(request: NextRequest): Promise<NextResponse | null> {
  if (!isDevAutologinRequest(request) && !isDevTailscaleAutologinRequest(request)) return null;
  const token = await mintDevAdminToken();
  if (!token) return null;
  const { pathname, searchParams } = request.nextUrl;
  const response = pathname === "/login"
    ? NextResponse.redirect(new URL(safeNextPath(searchParams.get("next")), request.url))
    : NextResponse.next();
  response.cookies.set(ADMIN_SESSION_COOKIE, token, DEV_AUTOLOGIN_COOKIE_OPTIONS);
  return response;
}

function expectedRequestOrigin(request: NextRequest): string {
  const publicHost = process.env.PUBLIC_HOST?.trim();
  if (!publicHost) return request.nextUrl.origin;

  const publicUrl = new URL(publicHost.includes("://") ? publicHost : `https://${publicHost}`);
  return publicUrl.origin;
}

function isLoopbackOrigin(origin: string | null, request: NextRequest): boolean {
  if (!origin) return false;
  try {
    const originUrl = new URL(origin);
    const requestHost = request.headers.get("host")?.toLowerCase();
    const hostname = originUrl.hostname.toLowerCase();
    return originUrl.protocol === "http:" &&
      (hostname === "localhost" || hostname === "127.0.0.1" || hostname === "[::1]") &&
      originUrl.host.toLowerCase() === requestHost;
  } catch {
    return false;
  }
}

// Page routes stay ungated for development, but /api/* is proxied (see
// next.config.ts rewrites) straight through to flipflop-api, which requires
// a Bearer admin token on its admin routers (get_current_admin). The browser
// only ever holds the token in this httpOnly cookie, so this is the one place
// that can attach it to the outgoing request.
export async function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  // Release probes need JSON source metadata, never a successful login page.
  // This endpoint contains no credentials or customer/business data.
  if (pathname === '/build-info' && request.method === 'GET') return NextResponse.next();
  // This switch exists only for local Playwright runs. Never let a deployment
  // environment setting disable the admin session checks.
  const playwrightTestMode =
    process.env.PLAYWRIGHT_TEST === "1" && process.env.NODE_ENV !== "production";
  let token = request.cookies.get(ADMIN_SESSION_COOKIE)?.value;
  let session = token ? await verifyAdminToken(token) : null;

  // Development convenience: a server opened directly as localhost, with the
  // explicit ADMIN_DEV_AUTOLOGIN opt-in, signs itself in. See lib/dev-autologin.ts.
  const devAutologin = isDevAutologinRequest(request);
  let devToken: string | null = null;
  if (devAutologin && !session) {
    devToken = await mintDevAdminToken();
    if (devToken) {
      token = devToken;
      session = await verifyAdminToken(devToken);
    }
  }
  const finish = (response: NextResponse): NextResponse => {
    clearLegacyAdminCookie(response);
    if (devToken) response.cookies.set(ADMIN_SESSION_COOKIE, devToken, DEV_AUTOLOGIN_COOKIE_OPTIONS);
    return response;
  };
  if (devAutologin && session && token && pathname === "/login") {
    const target = safeNextPath(request.nextUrl.searchParams.get("next"));
    return finish(NextResponse.redirect(new URL(target, request.url)));
  }

  if (pathname.startsWith("/api/") || pathname.startsWith("/proxy-api/")) {
    const stateChanging = ["POST", "PUT", "PATCH", "DELETE"].includes(request.method);
    if (
      stateChanging &&
      !playwrightTestMode &&
      request.headers.get("origin") !== expectedRequestOrigin(request) &&
      !(process.env.NODE_ENV !== "production" && isLoopbackOrigin(request.headers.get("origin"), request))
    ) {
      return finish(NextResponse.json(
        { detail: "Cross-origin request rejected" },
        { status: 403 },
      ));
    }

    if (!session || !token) {
      if (playwrightTestMode) return finish(NextResponse.next());
      return finish(NextResponse.json(
        { detail: "Authentication required" },
        { status: 401 },
      ));
    }
    const headers = new Headers(request.headers);
    headers.set("Authorization", `Bearer ${token}`);
    return finish(NextResponse.next({ request: { headers } }));
  }

  // Do not render dashboard pages without the session required by their API
  // calls. Previously these pages loaded first and produced a cascade of
  // "Missing authorization header" errors from their useEffect hooks.
  if (!session && !playwrightTestMode) {
    const autologin = await devAutologinResponse(request);
    if (autologin) return autologin;
  }

  if (pathname !== "/login" && !playwrightTestMode && (!session || !token)) {
    const loginUrl = new URL("/login", request.url);
    loginUrl.searchParams.set("reason", token ? "session_invalid" : "session_missing");
    loginUrl.searchParams.set("next", `${pathname}${request.nextUrl.search}`);
    return finish(NextResponse.redirect(loginUrl));
  }

  return finish(NextResponse.next());
}

export const config = {
  matcher: [
    // Run on every route except static assets (anything under public/, by
    // extension) and Next internals. Without the extension exclusion, image
    // requests like /pics/logo.png get caught by the "no session" branch
    // below and redirected to an HTML /login page instead of the image.
    "/((?!_next/static|_next/image|favicon.ico|api/session|.*\\.(?:png|jpg|jpeg|gif|webp|svg|ico|mp4|webm|woff2?|ttf|glb)$).*)",
  ],
};
