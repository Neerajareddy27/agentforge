import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { SESSION_COOKIE } from "@/lib/api";

/** The API rejected the saved token (expired, signed out elsewhere, or a different database): drop it and sign in again.
 *  Without this the middleware keeps treating the visitor as signed in and the pages fail. */
export async function GET() {
  (await cookies()).delete(SESSION_COOKIE);
  redirect("/login");
}
