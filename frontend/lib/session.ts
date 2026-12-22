"use server";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { API, SESSION_COOKIE, send } from "./api";

async function startSession(path: "/api/auth/login" | "/api/auth/signup", body: Record<string, string>, back: string) {
  const r = await fetch(`${API}${path}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const d = data?.detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((e: { msg: string }) => e.msg.replace("Value error, ", "")).join("; ") : "something went wrong";
    redirect(`${back}?err=${encodeURIComponent(msg)}`);
  }
  (await cookies()).set(SESSION_COOKIE, data.token, {
    httpOnly: true, sameSite: "lax", path: "/", maxAge: 60 * 60 * 24 * 14,
    secure: process.env.NODE_ENV === "production" && process.env.AGENTFORGE_INSECURE_COOKIES !== "1",
  });
  redirect("/");
}

export async function login(formData: FormData) {
  await startSession("/api/auth/login", { email: String(formData.get("email") ?? ""), password: String(formData.get("password") ?? "") }, "/login");
}

export async function signup(formData: FormData) {
  await startSession("/api/auth/signup", {
    email: String(formData.get("email") ?? ""), password: String(formData.get("password") ?? ""), name: String(formData.get("name") ?? ""),
  }, "/signup");
}

export async function demoLogin() {
  const r = await fetch(`${API}/api/auth/demo`, { method: "POST" });
  const data = await r.json().catch(() => null);
  if (!r.ok) redirect(`/login?err=${encodeURIComponent(data?.detail ?? "the demo is unavailable")}`);
  (await cookies()).set(SESSION_COOKIE, data.token, {
    httpOnly: true, sameSite: "lax", path: "/", maxAge: 60 * 60 * 24,
    secure: process.env.NODE_ENV === "production" && process.env.AGENTFORGE_INSECURE_COOKIES !== "1",
  });
  redirect("/agents/1");
}

export async function logout() {
  await send("POST", "/api/auth/logout");
  (await cookies()).delete(SESSION_COOKIE);
  redirect("/login");
}
