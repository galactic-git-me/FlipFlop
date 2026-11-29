"""OAuth and live publishing adapters for the supported social platforms."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import secrets
import socket
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.growth import SocialAccount
from app.services.social_token_crypto import decrypt_token, encrypt_token


META_GRAPH_ROOT = "https://graph.facebook.com/v27.0"
X_API_ROOT = "https://api.x.com/2"
SUPPORTED_PLATFORMS = frozenset({"facebook", "instagram", "x"})
OAUTH_STATE_TTL = timedelta(minutes=10)
MAX_VIDEO_BYTES = 100 * 1024 * 1024

API_ROOT = Path(__file__).resolve().parents[2]
BUILD_ROOT = API_ROOT.parent / "builds"
UPLOAD_ROOT = API_ROOT / "data" / "uploads"


class SocialProviderError(RuntimeError):
    def __init__(self, message: str, *, outcome_unknown: bool = False):
        self.outcome_unknown = outcome_unknown
        super().__init__(message)


def _now() -> datetime:
    return datetime.utcnow()


def _settings_for(platform: str) -> tuple[str, str, str]:
    settings = get_settings()
    if platform in {"facebook", "instagram"}:
        if not settings.social_meta_app_id or not settings.social_meta_app_secret:
            raise SocialProviderError("Configure SOCIAL_META_APP_ID and SOCIAL_META_APP_SECRET before connecting Meta accounts")
        return settings.social_meta_app_id, settings.social_meta_app_secret, settings.social_meta_redirect_uri
    if platform == "x":
        if not settings.social_x_client_id:
            raise SocialProviderError("Configure SOCIAL_X_CLIENT_ID before connecting X")
        return settings.social_x_client_id, settings.social_x_client_secret, settings.social_x_redirect_uri
    raise SocialProviderError(f"Unsupported social platform: {platform}")


async def start_oauth(db: AsyncSession, platform: str, account_id: int | None = None) -> str:
    if platform not in SUPPORTED_PLATFORMS:
        raise SocialProviderError(f"Unsupported social platform: {platform}")
    client_id, _, redirect_uri = _settings_for(platform)
    if not redirect_uri.startswith("https://") and not redirect_uri.startswith("http://localhost"):
        raise SocialProviderError("Social OAuth redirect URIs must use HTTPS outside local development")

    account = None
    if account_id is not None:
        account = await db.get(SocialAccount, account_id)
        if account is None or account.platform != platform:
            raise SocialProviderError("Social account not found")
    else:
        account = (
            await db.execute(
                select(SocialAccount).where(SocialAccount.platform == platform).order_by(SocialAccount.id).limit(1)
            )
        ).scalar_one_or_none()
    if account is None:
        raise SocialProviderError("Social account has not been initialized")

    state = secrets.token_urlsafe(32)
    account.oauth_state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    account.oauth_state_expires_at = _now() + OAUTH_STATE_TTL
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
    }

    if platform in {"facebook", "instagram"}:
        params["scope"] = ",".join(
            (
                "pages_show_list",
                "pages_read_engagement",
                "pages_manage_posts",
                "publish_video",
                *(
                    ("instagram_basic", "instagram_content_publish")
                    if platform == "instagram"
                    else ()
                ),
            )
        )
        return f"https://www.facebook.com/v27.0/dialog/oauth?{urlencode(params)}"

    verifier = secrets.token_urlsafe(64)
    account.oauth_code_verifier = verifier
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    params.update(
        {
            "scope": "tweet.read tweet.write users.read media.write offline.access",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"https://x.com/i/oauth2/authorize?{urlencode(params)}"


async def _consume_oauth_state(db: AsyncSession, platform: str | None, state: str) -> tuple[SocialAccount, str]:
    if not state:
        raise SocialProviderError("OAuth state is missing")
    digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
    statement = select(SocialAccount).where(
        SocialAccount.oauth_state_hash == digest,
        SocialAccount.oauth_state_expires_at > _now(),
    )
    if platform:
        statement = statement.where(SocialAccount.platform == platform)
    else:
        statement = statement.where(SocialAccount.platform.in_({"facebook", "instagram"}))
    account = (await db.execute(statement.with_for_update())).scalar_one_or_none()
    if account is None:
        raise SocialProviderError("OAuth state expired or has already been used")
    verifier = account.oauth_code_verifier
    account.oauth_state_hash = ""
    account.oauth_state_expires_at = None
    account.oauth_code_verifier = ""
    await db.flush()
    return account, verifier


def _provider_error(response: httpx.Response, provider: str, *, outcome_unknown: bool = False) -> SocialProviderError:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    error = payload.get("error") if isinstance(payload, dict) else None
    detail = (
        error.get("message")
        if isinstance(error, dict)
        else payload.get("detail") or payload.get("title")
        if isinstance(payload, dict)
        else None
    )
    message = str(detail or f"{provider} returned HTTP {response.status_code}")[:500]
    return SocialProviderError(
        f"{provider} rejected the request: {message}",
        outcome_unknown=outcome_unknown and response.status_code >= 500,
    )


async def _request_json(
    client: httpx.AsyncClient,
    provider: str,
    method: str,
    url: str,
    *,
    outcome_unknown: bool = False,
    **kwargs,
) -> dict:
    try:
        response = await client.request(method, url, **kwargs)
    except httpx.TimeoutException as exc:
        raise SocialProviderError(
            f"{provider} request timed out",
            outcome_unknown=outcome_unknown,
        ) from exc
    except httpx.TransportError as exc:
        raise SocialProviderError(
            f"Could not reach {provider}",
            outcome_unknown=outcome_unknown,
        ) from exc
    if response.status_code == 204:
        return {}
    if not response.is_success:
        raise _provider_error(response, provider, outcome_unknown=outcome_unknown)
    try:
        payload = response.json()
    except ValueError as exc:
        raise SocialProviderError(f"{provider} returned an invalid response") from exc
    if not isinstance(payload, dict):
        raise SocialProviderError(f"{provider} returned an invalid response")
    return payload


async def complete_oauth(db: AsyncSession, platform: str, code: str, state: str) -> int:
    if platform == "meta":
        return await _complete_meta_oauth(db, code, state)
    if platform == "x":
        return await _complete_x_oauth(db, code, state)
    raise SocialProviderError(f"Unsupported social platform: {platform}")


async def _complete_meta_oauth(db: AsyncSession, code: str, state: str) -> int:
    account, _ = await _consume_oauth_state(db, None, state)
    platform = account.platform
    app_id, app_secret, redirect_uri = _settings_for(platform)
    timeout = httpx.Timeout(60, connect=15)
    async with httpx.AsyncClient(timeout=timeout) as client:
        short_lived = await _request_json(
            client,
            "Meta",
            "GET",
            f"{META_GRAPH_ROOT}/oauth/access_token",
            params={
                "client_id": app_id,
                "client_secret": app_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        user_token = short_lived.get("access_token")
        if not user_token:
            raise SocialProviderError("Meta did not return an access token")
        long_lived = await _request_json(
            client,
            "GET",
            f"{META_GRAPH_ROOT}/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": user_token,
            },
        )
        user_token = long_lived.get("access_token")
        if not user_token:
            raise SocialProviderError("Meta did not return a long-lived access token")
        result = await _request_json(
            client,
            "GET",
            f"{META_GRAPH_ROOT}/me/accounts",
            params={
                "fields": "id,name,access_token,instagram_business_account{id,username}",
                "limit": 100,
            },
            headers={"Authorization": f"Bearer {user_token}"},
        )

    pages = result.get("data")
    if not isinstance(pages, list):
        raise SocialProviderError("Meta did not return any Pages")
    saved = 0
    selected_id = account.provider_account_id
    for page in pages:
        if not isinstance(page, dict) or not page.get("id") or not page.get("access_token"):
            continue
        if selected_id and str(page["id"]) != selected_id and (
            platform != "instagram"
            or str((page.get("instagram_business_account") or {}).get("id", "")) != selected_id
        ):
            continue
        if platform == "facebook":
            await _save_meta_account(
                db,
                platform,
                str(page["id"]),
                str(page.get("name") or "Facebook Page"),
                f"@{page.get('name')}" if page.get("name") else "",
                str(page["access_token"]),
                account,
            )
            saved += 1
        else:
            instagram = page.get("instagram_business_account")
            if not isinstance(instagram, dict) or not instagram.get("id"):
                continue
            username = str(instagram.get("username") or "")
            await _save_meta_account(
                db,
                platform,
                str(instagram["id"]),
                f"Instagram · @{username}" if username else "Instagram account",
                f"@{username}" if username else "",
                str(page["access_token"]),
                account,
            )
            saved += 1
    if saved == 0:
        expected = "a Facebook Page you can publish to" if platform == "facebook" else "an Instagram professional account linked to a Facebook Page"
        raise SocialProviderError(f"Meta did not find {expected}")
    return saved


async def _save_meta_account(
    db: AsyncSession,
    platform: str,
    provider_id: str,
    display_name: str,
    handle: str,
    page_token: str,
    initiating_account: SocialAccount,
) -> None:
    row = (
        await db.execute(
            select(SocialAccount).where(
                SocialAccount.platform == platform,
                SocialAccount.provider_account_id == provider_id,
            )
        )
    ).scalar_one_or_none()
    if row is None and not initiating_account.provider_account_id:
        row = initiating_account
    if row is None:
        row = SocialAccount(
            platform=platform,
            display_name=display_name,
            handle=handle,
            status="disabled",
            capability="full_api",
            health="connected_disabled",
        )
        db.add(row)
    row.display_name = display_name
    row.handle = handle
    row.provider_account_id = provider_id
    row.access_token = encrypt_token(page_token)
    row.refresh_token = ""
    row.token_expires_at = None
    row.capability = "full_api"
    row.status = "disabled"
    row.health = "connected_disabled"
    row.health_detail = "Connected. Enable this account in Growth Engine to allow approved posts to publish."
    row.last_checked_at = _now()


async def _complete_x_oauth(db: AsyncSession, code: str, state: str) -> int:
    account, verifier = await _consume_oauth_state(db, "x", state)
    if not verifier:
        raise SocialProviderError("X PKCE verifier is missing")
    client_id, client_secret, redirect_uri = _settings_for("x")
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
        "client_id": client_id,
    }
    auth = (client_id, client_secret) if client_secret else None
    timeout = httpx.Timeout(60, connect=15)
    async with httpx.AsyncClient(timeout=timeout) as client:
        token = await _request_json(
            client,
            "X",
            "POST",
            "https://api.x.com/2/oauth2/token",
            data=data,
            auth=auth,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        access_token = token.get("access_token")
        if not access_token:
            raise SocialProviderError("X did not return an access token")
        profile = await _request_json(
            client,
            "X",
            "GET",
            "https://api.x.com/2/users/me",
            params={"user.fields": "name,username"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    user = profile.get("data")
    if not isinstance(user, dict) or not user.get("id"):
        raise SocialProviderError("X did not return the connected account")
    account.provider_account_id = str(user["id"])
    account.display_name = str(user.get("name") or "X account")
    username = str(user.get("username") or "")
    account.handle = f"@{username}" if username else ""
    account.access_token = encrypt_token(str(access_token))
    account.refresh_token = encrypt_token(str(token.get("refresh_token") or ""))
    expires_in = token.get("expires_in")
    account.token_expires_at = _now() + timedelta(seconds=int(expires_in)) if expires_in else None
    account.capability = "full_api"
    account.status = "disabled"
    account.health = "connected_disabled"
    account.health_detail = "Connected. Enable this account in Growth Engine to allow approved posts to publish."
    account.last_checked_at = _now()
    return 1


async def disconnect_account(account: SocialAccount) -> None:
    account.provider_account_id = ""
    account.access_token = ""
    account.refresh_token = ""
    account.token_expires_at = None
    account.oauth_state_hash = ""
    account.oauth_state_expires_at = None
    account.oauth_code_verifier = ""
    account.status = "not_configured"
    account.capability = "full_api" if account.platform in SUPPORTED_PLATFORMS else "assisted"
    account.health = "not_configured"
    account.health_detail = ""
    account.last_checked_at = _now()


async def _x_access_token(account: SocialAccount) -> str:
    current = decrypt_token(account.access_token)
    if not current:
        raise SocialProviderError("X account is not connected")
    if not account.token_expires_at or account.token_expires_at > _now() + timedelta(minutes=5):
        return current
    refresh = decrypt_token(account.refresh_token)
    if not refresh:
        account.status = "expired"
        account.health = "expired"
        account.health_detail = "Reconnect this X account to continue publishing."
        raise SocialProviderError("X access token expired; reconnect the account")
    client_id, client_secret, _ = _settings_for("x")
    auth = (client_id, client_secret) if client_secret else None
    data = {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id}
    async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=15)) as client:
        token = await _request_json(
            client,
            "X",
            "POST",
            "https://api.x.com/2/oauth2/token",
            data=data,
            auth=auth,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if not token.get("access_token"):
        raise SocialProviderError("X could not refresh the account token")
    account.access_token = encrypt_token(str(token["access_token"]))
    if token.get("refresh_token"):
        account.refresh_token = encrypt_token(str(token["refresh_token"]))
    expires_in = token.get("expires_in")
    account.token_expires_at = _now() + timedelta(seconds=int(expires_in)) if expires_in else None
    account.last_checked_at = _now()
    return str(token["access_token"])


def public_media_url(url: str) -> str:
    settings = get_settings()
    result = urljoin(settings.social_public_media_base_url.rstrip("/") + "/", url)
    parts = urlsplit(result)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443):
        raise SocialProviderError("Media must be available from a public HTTPS URL")
    return result


def _local_video_path(url: str) -> Path | None:
    parts = urlsplit(url)
    if parts.netloc and parts.hostname not in {"www.theflipflop.shop", "theflipflop.shop", "localhost", "127.0.0.1"}:
        return None
    path = parts.path
    roots = (("/api/builds/", BUILD_ROOT), ("/api/uploads/", UPLOAD_ROOT))
    for prefix, root in roots:
        if path.startswith(prefix):
            candidate = (root / path[len(prefix):]).resolve()
            if not candidate.is_relative_to(root.resolve()) or candidate.suffix.lower() != ".mp4":
                raise SocialProviderError("Only MP4 video assets are supported")
            if candidate.is_file():
                return candidate
            raise SocialProviderError("The approved video asset is missing from the publishing server")
    return None


async def _read_video(url: str) -> bytes:
    local = _local_video_path(url)
    if local:
        data = await asyncio.to_thread(local.read_bytes)
    else:
        public_url = public_media_url(url)
        parts = urlsplit(public_url)
        addresses = await asyncio.to_thread(socket.getaddrinfo, parts.hostname, 443)
        if any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
            raise SocialProviderError("Video URLs must resolve to a public IP address")
        data = bytearray()
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15), follow_redirects=False) as client:
            try:
                async with client.stream("GET", public_url) as response:
                    if response.is_redirect:
                        raise SocialProviderError("Video redirects are not supported")
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_VIDEO_BYTES:
                            raise SocialProviderError("Videos must be 100 MB or smaller for live posting")
            except httpx.HTTPStatusError as exc:
                raise SocialProviderError(f"Could not download video asset (HTTP {exc.response.status_code})") from exc
            except httpx.TransportError as exc:
                raise SocialProviderError("Could not download video asset") from exc
        data = bytes(data)
    if not data:
        raise SocialProviderError("Video asset is empty")
    if len(data) > MAX_VIDEO_BYTES:
        raise SocialProviderError("Videos must be 100 MB or smaller for live posting")
    return data


async def _read_image(url: str) -> bytes:
    from app.services.channel_images import load_original

    try:
        return await load_original(url)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise SocialProviderError("Could not load the approved image asset") from exc


async def publish_live(
    account: SocialAccount,
    *,
    copy: str,
    link_url: str,
    media: list[dict],
) -> dict:
    if account.platform not in SUPPORTED_PLATFORMS or account.capability != "full_api":
        raise SocialProviderError(f"No live publisher is available for {account.platform}")
    if len(media) > 1:
        raise SocialProviderError("Live publishing currently supports one image or video per post")
    if account.platform == "x":
        return await _publish_x(account, copy, link_url, media)
    if not account.provider_account_id:
        raise SocialProviderError(f"{account.platform} account is not connected")
    token = decrypt_token(account.access_token)
    if not token:
        raise SocialProviderError(f"{account.platform} account is not connected")
    if account.platform == "facebook":
        return await _publish_facebook(account, token, copy, link_url, media)
    return await _publish_instagram(account, token, copy, link_url, media)


async def _publish_facebook(account: SocialAccount, token: str, copy: str, link_url: str, media: list[dict]) -> dict:
    page_id = account.provider_account_id
    timeout = httpx.Timeout(180, connect=15)
    async with httpx.AsyncClient(timeout=timeout) as client:
        if not media:
            data = {"message": copy, "access_token": token}
            if link_url:
                data["link"] = link_url
            payload = await _request_json(
                client, "Facebook", "POST", f"{META_GRAPH_ROOT}/{page_id}/feed",
                data=data, outcome_unknown=True,
            )
        elif media[0]["kind"] == "image":
            caption = copy
            if link_url and link_url not in caption:
                caption = f"{caption}\n\n{link_url}"
            payload = await _request_json(
                client, "Facebook", "POST", f"{META_GRAPH_ROOT}/{page_id}/photos",
                data={
                    "url": public_media_url(media[0]["url"]),
                    "caption": caption,
                    "published": "true",
                    "access_token": token,
                },
                outcome_unknown=True,
            )
        elif media[0]["kind"] == "video":
            video = await _read_video(media[0]["url"])
            description = copy
            if link_url and link_url not in description:
                description = f"{description}\n\n{link_url}"
            payload = await _request_json(
                client,
                "Facebook",
                "POST",
                f"https://graph-video.facebook.com/v27.0/{page_id}/videos",
                data={"description": description, "access_token": token},
                files={"source": ("video.mp4", video, "video/mp4")},
                outcome_unknown=True,
            )
        else:
            raise SocialProviderError("Facebook supports one approved image or MP4 video per post")
    post_id = payload.get("post_id") or payload.get("id")
    if not post_id:
        raise SocialProviderError("Facebook did not confirm the published post", outcome_unknown=True)
    return {"status": "published", "provider_post_id": str(post_id), "error": ""}


async def _publish_instagram(account: SocialAccount, token: str, copy: str, link_url: str, media: list[dict]) -> dict:
    if not media:
        raise SocialProviderError("Instagram publishing requires one approved image or MP4 video")
    caption = copy
    if link_url and link_url not in caption:
        caption = f"{caption}\n\n{link_url}"
    item = media[0]
    if item["kind"] not in {"image", "video"}:
        raise SocialProviderError("Instagram supports one approved image or MP4 video per post")
    fields = {
        "caption": caption,
        "access_token": token,
        "image_url" if item["kind"] == "image" else "video_url": public_media_url(item["url"]),
    }
    if item["kind"] == "video":
        fields["media_type"] = "REELS"
    timeout = httpx.Timeout(180, connect=15)
    async with httpx.AsyncClient(timeout=timeout) as client:
        container = await _request_json(
            client, "Instagram", "POST", f"{META_GRAPH_ROOT}/{account.provider_account_id}/media", data=fields
        )
        container_id = container.get("id")
        if not container_id:
            raise SocialProviderError("Instagram did not create a media container")
        if item["kind"] == "video":
            ready = False
            for _ in range(20):
                status = await _request_json(
                    client,
                    "Instagram",
                    "GET",
                    f"{META_GRAPH_ROOT}/{container_id}",
                    params={"fields": "status_code"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                status_code = status.get("status_code")
                if status_code == "FINISHED":
                    ready = True
                    break
                if status_code in {"ERROR", "EXPIRED"}:
                    raise SocialProviderError(f"Instagram video processing failed ({status_code})")
                await asyncio.sleep(3)
            if not ready:
                raise SocialProviderError("Instagram video is still processing; try publishing it again later")
        published = await _request_json(
            client,
            "Instagram",
            "POST",
            f"{META_GRAPH_ROOT}/{account.provider_account_id}/media_publish",
            data={"creation_id": str(container_id), "access_token": token},
            outcome_unknown=True,
        )
    post_id = published.get("id")
    if not post_id:
        raise SocialProviderError("Instagram did not confirm the published post", outcome_unknown=True)
    return {"status": "published", "provider_post_id": str(post_id), "error": ""}


async def _publish_x(account: SocialAccount, copy: str, link_url: str, media: list[dict]) -> dict:
    token = await _x_access_token(account)
    text = copy
    if link_url and link_url not in text:
        text = f"{text}\n\n{link_url}"
    timeout = httpx.Timeout(180, connect=15)
    async with httpx.AsyncClient(timeout=timeout) as client:
        media_ids: list[str] = []
        if media:
            item = media[0]
            if item["kind"] == "image":
                image = await _read_image(item["url"])
                uploaded = await _request_json(
                    client,
                    "X",
                    "POST",
                    f"{X_API_ROOT}/media/upload",
                    data={"media_category": "tweet_image"},
                    files={"media": ("image.jpg", image, "image/jpeg")},
                    headers={"Authorization": f"Bearer {token}"},
                )
                media_id = ((uploaded.get("data") or {}).get("id"))
                if not media_id:
                    raise SocialProviderError("X did not return an uploaded image ID")
                media_ids.append(str(media_id))
            elif item["kind"] == "video":
                video = await _read_video(item["url"])
                initialized = await _request_json(
                    client,
                    "X",
                    "POST",
                    f"{X_API_ROOT}/media/upload/initialize",
                    json={"media_type": "video/mp4", "total_bytes": len(video), "media_category": "tweet_video"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                media_id = ((initialized.get("data") or {}).get("id"))
                if not media_id:
                    raise SocialProviderError("X did not initialize video upload")
                for segment_index, start in enumerate(range(0, len(video), 4 * 1024 * 1024)):
                    chunk = video[start:start + 4 * 1024 * 1024]
                    await _request_json(
                        client,
                        "X",
                        "POST",
                        f"{X_API_ROOT}/media/upload/{media_id}/append",
                        data={"segment_index": str(segment_index)},
                        files={"media": ("chunk", chunk, "application/octet-stream")},
                        headers={"Authorization": f"Bearer {token}"},
                    )
                finalized = await _request_json(
                    client,
                    "X",
                    "POST",
                    f"{X_API_ROOT}/media/upload/{media_id}/finalize",
                    headers={"Authorization": f"Bearer {token}"},
                )
                processing = (finalized.get("data") or {}).get("processing_info")
                for _ in range(20):
                    if not processing or processing.get("state") == "succeeded":
                        break
                    if processing.get("state") == "failed":
                        raise SocialProviderError("X could not process the uploaded video")
                    await asyncio.sleep(min(max(int(processing.get("check_after_secs") or 1), 1), 10))
                    status = await _request_json(
                        client,
                        "X",
                        "GET",
                        f"{X_API_ROOT}/media/upload",
                        params={"command": "STATUS", "media_id": str(media_id)},
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    processing = (status.get("data") or {}).get("processing_info")
                if processing and processing.get("state") != "succeeded":
                    raise SocialProviderError("X video is still processing; try publishing it again later")
                media_ids.append(str(media_id))
            else:
                raise SocialProviderError("X supports one approved image or MP4 video per post")
        post_body: dict = {"text": text}
        if media_ids:
            post_body["media"] = {"media_ids": media_ids}
        created = await _request_json(
            client,
            "X",
            "POST",
            f"{X_API_ROOT}/tweets",
            json=post_body,
            headers={"Authorization": f"Bearer {token}"},
            outcome_unknown=True,
        )
    post_id = (created.get("data") or {}).get("id")
    if not post_id:
        raise SocialProviderError("X did not confirm the published post", outcome_unknown=True)
    return {"status": "published", "provider_post_id": str(post_id), "error": ""}
