import { NextRequest, NextResponse } from "next/server";

const BACKEND_URL = process.env.BACKEND_URL || "http://localhost:4311";

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  try {
    const form = await request.formData();
    const response = await fetch(`${BACKEND_URL}/api/assets-3d/${encodeURIComponent(id)}/preview`, {
      method: "POST",
      headers: {
        "Authorization": request.headers.get("authorization") || "",
        "Cookie": request.headers.get("cookie") || "",
      },
      body: form,
    });
    const data = await response.json();
    return NextResponse.json(data, { status: response.status });
  } catch (error) {
    console.error("Error saving rendered 3D preview:", error);
    return NextResponse.json({ error: "Could not save rendered 3D preview" }, { status: 500 });
  }
}
