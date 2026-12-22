"use client";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

/** Re-fetch the page every few seconds while something (an eval run) is still in progress. */
export default function AutoRefresh({ seconds = 3 }: { seconds?: number }) {
  const router = useRouter();
  useEffect(() => {
    const t = setInterval(() => router.refresh(), seconds * 1000);
    return () => clearInterval(t);
  }, [router, seconds]);
  return null;
}
