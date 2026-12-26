import { NextResponse } from "next/server";

export async function GET() {
  const base = process.env.API_BACKEND_URL ||
    (process.env.NEXT_PUBLIC_API_BASE_URL?.startsWith("http") ? process.env.NEXT_PUBLIC_API_BASE_URL : "http://127.0.0.1:8000");
  try {
    const upstream = await fetch(`${base.replace(/\/$/, "")}/reel-capabilities`, { cache: "no-store" });
    if (!upstream.ok) throw new Error("Unavailable");
    return NextResponse.json(await upstream.json(), { headers: { "Cache-Control": "no-store" } });
  } catch {
    return NextResponse.json({ detail: "Capabilities unavailable" }, { status: 503, headers: { "Cache-Control": "no-store" } });
  }
}
