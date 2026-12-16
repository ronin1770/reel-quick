"use client";

import { createContext, useContext, useState, type ReactNode } from "react";
import { createDefaultConfig, type OnScreenTextConfig } from "@/components/postCreationWizard/config";

type WizardContextValue = {
  config: OnScreenTextConfig;
  setConfig: (config: OnScreenTextConfig) => void;
};
const WizardContext = createContext<WizardContextValue | null>(null);

export function PostCreationWizardProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState(createDefaultConfig);
  return <WizardContext.Provider value={{ config, setConfig }}>{children}</WizardContext.Provider>;
}

export function usePostCreationWizard() {
  const value = useContext(WizardContext);
  if (!value) throw new Error("Post creation wizard provider is missing");
  return value;
}
