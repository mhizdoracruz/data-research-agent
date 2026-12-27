"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { consumeOAuthFragmentToken, fetchCurrentUser } from "@/lib/auth-api";

export default function AuthCallbackPage() {
  const router = useRouter();
  const [statusText, setStatusText] = useState("Completing Google sign-in...");

  useEffect(() => {
    let active = true;
    async function finalize() {
      const token = consumeOAuthFragmentToken();
      if (!token) {
        if (active) setStatusText("Missing OAuth token fragment. Please try signing in again.");
        return;
      }
      try {
        await fetchCurrentUser();
        if (active) router.replace("/");
      } catch (err) {
        if (active) {
          setStatusText(err instanceof Error ? err.message : "Authentication failed.");
        }
      }
    }
    void finalize();
    return () => {
      active = false;
    };
  }, [router]);

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <p className="text-sm text-neutral-700">{statusText}</p>
    </main>
  );
}
