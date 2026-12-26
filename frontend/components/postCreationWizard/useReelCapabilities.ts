"use client";

import { useEffect, useState } from "react";

export type ReelCapabilities = {
  demo_site: boolean;
  features: { upload: boolean; render: boolean; noise_reduction: boolean; mcp: boolean };
  supported_formats: string[];
  limits: { max_upload_bytes: number; max_assets_per_draft: number; max_text_length: number };
};

export function useReelCapabilities() {
  const [capabilities, setCapabilities] = useState<ReelCapabilities | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/reel-capabilities", { cache: "no-store", signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error("Capabilities unavailable");
        const value = await response.json() as ReelCapabilities;
        if (!value.features || typeof value.demo_site !== "boolean") throw new Error("Invalid capabilities");
        setCapabilities(value);
      })
      .catch(() => setCapabilities(null));
    return () => controller.abort();
  }, []);
  return capabilities;
}
