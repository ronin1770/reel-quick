"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { usePostCreationWizard } from "@/components/postCreationWizard/PostCreationWizardContext";
import { validateConfig, trimConfig } from "@/components/postCreationWizard/config";
import { useReelCapabilities } from "@/components/postCreationWizard/useReelCapabilities";

type ApiFieldError = { loc?: (string | number)[]; msg?: string };

function submissionError(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const fields = detail.filter((item): item is ApiFieldError => item !== null && typeof item === "object");
    if (fields.some((item) => item.loc?.at(-1) === "position")) {
      return "The backend is running an older wizard version. Restart the backend and video worker, then try again.";
    }
    return fields.map((item) => {
      const field = item.loc?.slice(1).join(" → ") || "Request";
      return `${field}: ${item.msg || "Invalid value"}`;
    }).join("\n") || "The video settings were rejected. Please review them and try again.";
  }
  return "Unable to queue video. Please try again.";
}

export default function PostCreationWizardStep4() {
  const capabilities = useReelCapabilities();
  const router = useRouter();
  const { config, videoAsset, timings, duration } = usePostCreationWizard();
  const busy = useRef(false);
  const [submitting, setSubmitting] = useState(false);
  const [noiseReduction, setNoiseReduction] = useState(false);
  const [error, setError] = useState("");
  const submit = async () => {
    if (!capabilities?.features.render) return;
    if (busy.current) return;
    setError("");
    if (!videoAsset || !timings || !duration) return setError("Upload a video and wait for its duration to load in Step 2.");
    if (Object.keys(validateConfig(config)).length) return setError("Correct the text settings in Step 1.");
    for (const key of ["hookTitle", "hookDescription", "watermark"] as const) {
      const { start, end } = timings[key];
      if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || start >= end || end > duration) return setError(`Correct ${key} timing in Step 2.`);
    }
    const snapshot = trimConfig(config);
    const layer = (key: "hookTitle" | "hookDescription" | "watermark") => ({ ...snapshot[key], ...timings[key] });
    const payload = { asset_id: videoAsset.asset_id, hookTitle: layer("hookTitle"), hookDescription: layer("hookDescription"), watermark: layer("watermark"), noise_reduction: noiseReduction, engine: "deepfilternet" };
    const serialized = JSON.stringify(payload);
    const saved = sessionStorage.getItem("wizard-generate-request");
    let request: { payload: string; key: string } | null = null;
    try { if (saved) request = JSON.parse(saved); } catch { /* Invalid cache. */ }
    if (!request || request.payload !== serialized) {
      request = { payload: serialized, key: crypto.randomUUID() };
      sessionStorage.setItem("wizard-generate-request", JSON.stringify(request));
    }
    busy.current = true;
    setSubmitting(true);
    try {
      const response = await fetch("/api/wizard/generate", { method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": request.key }, body: serialized });
      const result = await response.json();
      if (!response.ok) throw new Error(submissionError(result.detail));
      localStorage.removeItem("post-creation-wizard-v1");
      sessionStorage.removeItem("wizard-generate-request");
      router.push(`/videos?job=${encodeURIComponent(result.job_id)}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to queue video.");
    } finally { busy.current = false; setSubmitting(false); }
  };
  return <div className="mx-auto w-full max-w-6xl">
    <p className="text-sm font-semibold uppercase tracking-[0.25em] text-soft">Post Creation Wizard · Step 4</p>
    <h1 className="mt-2 font-display text-3xl font-semibold sm:text-4xl">Generate and Export</h1>
    {capabilities?.demo_site && <p role="status" className="mt-2">Demo Mode · Rendering and noise reduction are unavailable. You can explore the wizard and sample preview.</p>}
    {!capabilities && <p role="status" className="mt-2">Rendering availability is being checked.</p>}
    <section className="neon-panel mt-6 rounded-3xl p-7">
      <p className="text-muted">Your video will process in the background. Follow its progress on the Videos page.</p>
      <label className="mt-5 flex items-center gap-2"><input type="checkbox" disabled={!capabilities?.features.noise_reduction} checked={noiseReduction} onChange={event => setNoiseReduction(event.target.checked)} /> Reduce audio noise with DeepFilterNet</label>
      {error && <p role="alert" className="mt-4 whitespace-pre-line text-status-error">{error}</p>}
      <button type="button" onClick={submit} disabled={submitting || !capabilities?.features.render} className="neon-button neon-button-primary mt-5">{submitting ? "Submitting…" : "Generate Video"}</button>
    </section>
    <nav aria-label="Wizard steps" className="mt-6"><Link href="/post-wizard/step-3" className="neon-button neon-button-ghost">Back to Review</Link></nav>
  </div>;
}
