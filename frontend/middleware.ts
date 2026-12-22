import { NextResponse, type NextRequest } from "next/server";

const PUBLIC = ["/login", "/signup"];

/** Signed-out visitors only see the sign-in pages. (The API still checks every token; this is just navigation.) */
export function middleware(req: NextRequest) {
  const signedIn = Boolean(req.cookies.get("af_session")?.value);
  const isPublic = PUBLIC.some((p) => req.nextUrl.pathname.startsWith(p));
  if (!signedIn && !isPublic) return NextResponse.redirect(new URL("/login", req.url));
  if (signedIn && isPublic) return NextResponse.redirect(new URL("/", req.url));
  return NextResponse.next();
}

export const config = { matcher: ["/((?!_next/|favicon|api/).*)"] };
