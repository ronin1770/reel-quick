"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { createDefaultConfig, type OnScreenTextConfig } from "@/components/postCreationWizard/config";

type WizardContextValue = {
  config: OnScreenTextConfig;
  setConfig: (config: OnScreenTextConfig) => void;
  videoAsset: WizardVideoAsset | null;
  setVideoAsset: (asset: WizardVideoAsset | null) => void;
};
export type WizardVideoAsset = { asset_id: string; file_name: string; size: number; media_type: string; preview_url: string };
const WizardContext = createContext<WizardContextValue | null>(null);

export function PostCreationWizardProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState(createDefaultConfig);
  const [videoAsset, setVideoAsset] = useState<WizardVideoAsset | null>(null);
  const [hydrated, setHydrated] = useState(false);
  useEffect(() => {
    try {
      const saved = localStorage.getItem("post-creation-wizard-v1");
      if (saved) {
        const state = JSON.parse(saved);
        queueMicrotask(() => {
          if (state.config) setConfig(state.config);
          if (state.videoAsset && /^[0-9a-f]{32}$/.test(state.videoAsset.asset_id)) setVideoAsset(state.videoAsset);
          setHydrated(true);
        });
        return;
      }
    } catch { /* Invalid local state is ignored. */ }
    queueMicrotask(() => setHydrated(true));
  }, []);
  useEffect(() => {
    if (hydrated) localStorage.setItem("post-creation-wizard-v1", JSON.stringify({ config, videoAsset }));
  }, [config, videoAsset, hydrated]);
  return <WizardContext.Provider value={{ config, setConfig, videoAsset, setVideoAsset }}>{children}</WizardContext.Provider>;
}

export function usePostCreationWizard() {
  const value = useContext(WizardContext);
  if (!value) throw new Error("Post creation wizard provider is missing");
  return value;
}
