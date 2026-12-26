"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import TextStyleSection from "@/components/postCreationWizard/TextStyleSection";
import { usePostCreationWizard } from "@/components/postCreationWizard/PostCreationWizardContext";
import { trimConfig, validateConfig, type TextKey, type ValidationErrors } from "@/components/postCreationWizard/config";
import { useReelCapabilities } from "@/components/postCreationWizard/useReelCapabilities";

const sections: { key: TextKey; label: string }[] = [
  { key: "hookTitle", label: "Hook Title" },
  { key: "hookDescription", label: "Hook Short Description" },
  { key: "watermark", label: "Watermark" },
];

export default function PostCreationWizardStep1() {
  const capabilities = useReelCapabilities();
  const router = useRouter();
  const { config, setConfig } = usePostCreationWizard();
  const [errors, setErrors] = useState<ValidationErrors>({});
  const [isNavigating, setIsNavigating] = useState(false);
  const titleRef = useRef<HTMLInputElement>(null);

  const next = (event: React.FormEvent) => {
    event.preventDefault();
    if (isNavigating) return;
    const nextConfig = trimConfig(config);
    const nextErrors = validateConfig(nextConfig);
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length) {
      if (nextErrors.hookTitle) titleRef.current?.focus();
      else {
        const firstKey = Object.keys(nextErrors)[0];
        const [field, property] = firstKey.split(".");
        const suffix = property === "fontFamily" ? "font" : property === "fontSize" ? "size" : "color";
        document.getElementById(`post-wizard-${field}-${suffix}`)?.focus();
      }
      return;
    }
    setConfig(nextConfig);
    setIsNavigating(true);
    router.push("/post-wizard/step-2");
  };

  return (
    <div className="mx-auto w-full max-w-6xl">
      <div className="mb-8">
        <p className="text-sm font-semibold uppercase tracking-[0.25em] text-soft">Post Creation Wizard · Step 1</p>
        <h1 className="mt-2 font-display text-3xl font-semibold sm:text-4xl">On-screen text</h1>
        {capabilities?.demo_site && <span className="neon-chip mt-2">Demo Mode</span>}
        <p className="mt-2 text-muted">Set the text and style for your reel.</p>
      </div>
      <form onSubmit={next} noValidate className="space-y-5">
        {sections.map(({ key, label }) => (
          <TextStyleSection key={key} fieldKey={key} label={label} value={config[key]} errors={errors} inputRef={key === "hookTitle" ? titleRef : undefined} onChange={(value) => {
            setConfig({ ...config, [key]: value });
            setErrors((current) => {
              const copy = { ...current };
              delete copy[key];
              delete copy[`${key}.fontFamily`];
              delete copy[`${key}.fontSize`];
              delete copy[`${key}.fontColor`];
              return copy;
            });
          }} />
        ))}
        <div className="flex justify-end pt-2"><button type="submit" disabled={isNavigating} className="neon-button neon-button-primary">Next</button></div>
      </form>
    </div>
  );
}
