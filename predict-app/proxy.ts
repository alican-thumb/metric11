import { clerkMiddleware, createRouteMatcher } from "@clerk/nextjs/server";
import { NextResponse } from "next/server";
import { landing, SOURCE_COOKIE, WINDOW_SECONDS } from "@/lib/amigo-source";

const isProtectedRoute = createRouteMatcher([
  "/predictions(.*)",
  "/api/predictions(.*)",
  "/profil(.*)",
  "/api/user(.*)",
  "/gruplar(.*)",
  "/api/groups(.*)",
]);

export default clerkMiddleware(async (auth, req) => {
  if (isProtectedRoute(req)) {
    await auth.protect();
  }
  if (req.nextUrl.pathname === "/taraftar" && req.headers.get("sec-fetch-dest") === "document"
      && !req.headers.has("next-router-prefetch") && req.headers.get("purpose") !== "prefetch") {
    const value = landing(req.nextUrl.searchParams, Date.now());
    if (value && !req.cookies.has(SOURCE_COOKIE)) {
      const response = NextResponse.next();
      response.cookies.set(SOURCE_COOKIE, value, {
        httpOnly: true, sameSite: "lax", secure: req.nextUrl.protocol === "https:",
        path: "/", maxAge: WINDOW_SECONDS,
      });
      return response;
    }
  }
});

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
