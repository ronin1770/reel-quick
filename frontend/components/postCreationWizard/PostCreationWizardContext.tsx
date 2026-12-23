"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { createDefaultConfig, type OnScreenTextConfig } from "@/components/postCreationWizard/config";

export type WizardTimings = Record<"hookTitle" | "hookDescription" | "watermark", { start: number; end: number }>;
export const defaultWizardTimings = (d: number): WizardTimings => ({ hookTitle: { start: 0, end: d * .2 }, hookDescription: { start: d * .2, end: d * .8 }, watermark: { start: d * .8, end: d } });

type WizardContextValue = {
  timings: WizardTimings | null;
  setTimings: (value: WizardTimings | null) => void;
  duration: number | null;
  setDuration: (value: number | null) => void;
  config: OnScreenTextConfig;
  setConfig: (config: OnScreenTextConfig) => void;
  videoAsset: WizardVideoAsset | null;
  setVideoAsset: (asset: WizardVideoAsset | null) => void;
};
export type WizardVideoAsset = { asset_id: string; file_name: string; size: number; media_type: string; preview_url: string };
const WizardContext = createContext<WizardContextValue | null>(null);

export function PostCreationWizardProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState(createDefaultConfig);
  const [timings, setTimings] = useState<WizardTimings | null>(null);
  const [duration, setDuration] = useState<number | null>(null);
  const [videoAsset, setVideoAsset] = useState<WizardVideoAsset | null>(null);
  const [hydrated, setHydrated] = useState(false);
  useEffect(() => {
    try {
      const saved = localStorage.getItem("post-creation-wizard-v1");
      if (saved) {
        const state = JSON.parse(saved);
        queueMicrotask(() => {
          if (state.config) {
            const fallback = createDefaultConfig();
            setConfig({
              hookTitle: { ...fallback.hookTitle, ...state.config.hookTitle },
              hookDescription: { ...fallback.hookDescription, ...state.config.hookDescription },
              watermark: { ...fallback.watermark, ...state.config.watermark },
            });
          }
          if (state.timings) setTimings(state.timings);
          if (state.duration) setDuration(state.duration);
          if (state.videoAsset && /^[0-9a-f]{32}$/.test(state.videoAsset.asset_id)) setVideoAsset(state.videoAsset);
          setHydrated(true);
        });
        return;
      }
    } catch { /* Invalid local state is ignored. */ }
    queueMicrotask(() => setHydrated(true));
  }, []);
  useEffect(() => {
    if (hydrated) localStorage.setItem("post-creation-wizard-v1", JSON.stringify({ config, videoAsset, timings, duration }));
  }, [config, videoAsset, timings, duration, hydrated]);
  return <WizardContext.Provider value={{ config, setConfig, videoAsset, setVideoAsset, timings, setTimings, duration, setDuration }}>{children}</WizardContext.Provider>;
}

export function usePostCreationWizard() {
  const value = useContext(WizardContext);
  if (!value) throw new Error("Post creation wizard provider is missing");
  return value;
}
