"use client";

import Link from "next/link";
import { useRef, useState, type CSSProperties, type PointerEvent } from "react";
import type { TextKey, TextStyle } from "@/components/postCreationWizard/config";
import { usePostCreationWizard, defaultWizardTimings, type WizardVideoAsset } from "@/components/postCreationWizard/PostCreationWizardContext";
import { useReelCapabilities } from "@/components/postCreationWizard/useReelCapabilities";

const MAX_BYTES = 1_000_000_000;
const VIDEO_TYPES = ["video/mp4", "video/webm", "video/quicktime"];

function PreviewText({ value, label }: { value: TextStyle; label: string }) {
  const style: CSSProperties = {
    fontFamily: `"${value.fontFamily}", sans-serif`,
    fontSize: `${value.fontSize}px`,
    color: value.fontColor,
    fontWeight: 700,
    textShadow: "0 2px 5px #000, 0 0 12px #000",
  };
  return <p className="break-words whitespace-pre-wrap px-3 text-center leading-tight" style={style}>{value.text || label}</p>;
}

export default function PostCreationWizardStep2() {
  const capabilities = useReelCapabilities();
  const demo = capabilities?.demo_site === true;
  const { config, setConfig, videoAsset, setVideoAsset, timings, setTimings, duration, setDuration } = usePostCreationWizard();
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const dragging = useRef<TextKey | null>(null);
  const moveLayer = (event: PointerEvent<HTMLDivElement>, key: TextKey) => {
    if (dragging.current !== key) return;
    const frame = event.currentTarget.parentElement?.getBoundingClientRect();
    if (!frame) return;
    const yPercent = Math.max(0, Math.min(100, Math.round((event.clientY - frame.top) / frame.height * 100)));
    setConfig({ ...config, [key]: { ...config[key], yPercent } });
  };

  const selectFile = (candidate: File | null) => {
    if (!capabilities?.features.upload) return;
    setError("");
    setFile(null);
    if (!candidate) return;
    if (!VIDEO_TYPES.includes(candidate.type)) return setError("Choose an MP4, WebM, or MOV video.");
    if (candidate.size === 0) return setError("Choose a nonempty video.");
    if (candidate.size > MAX_BYTES) return setError("Video must be 1,000 MB or smaller.");
    setFile(candidate);
  };

  const upload = () => {
    if (!capabilities?.features.upload) return;
    if (!file || uploading) return;
    const xhr = new XMLHttpRequest();
    setUploading(true);
    setProgress(0);
    setError("");
    xhr.open("POST", "/api/wizard/video-assets");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) setProgress(Math.round(event.loaded / event.total * 100));
    };
    xhr.onload = () => {
      setUploading(false);
      if (xhr.status === 201) {
        const asset = JSON.parse(xhr.responseText) as WizardVideoAsset;
        setVideoAsset(asset);
        setTimings(null);
        setDuration(null);
        setFile(null);
        setProgress(null);
      } else {
        let message = "Upload failed. Please retry.";
        try { message = JSON.parse(xhr.responseText).detail || message; } catch { /* Keep fallback. */ }
        setError(message);
      }
    };
    xhr.onerror = () => { setUploading(false); setError("Upload failed. Please retry."); };
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  };

  return (
    <div className="mx-auto w-full max-w-6xl">
      <p className="text-sm font-semibold uppercase tracking-[0.25em] text-soft">Post Creation Wizard · Step 2</p>
      <h1 className="mt-2 font-display text-3xl font-semibold">Video upload</h1>
      {demo && <p role="status" className="mt-2">Demo Mode · Preview the sample video and edit text. Uploads are unavailable.</p>}
      {!capabilities && <p role="status" className="mt-2">Upload availability is being checked.</p>}
      {demo && <video aria-label="Demo portrait video preview" controls preload="metadata" src="/demo-portrait.mp4" className="mx-auto mt-4 aspect-[9/16] w-full max-w-[360px]" />}
      <section className="neon-panel mt-6 rounded-3xl p-7">
        <label htmlFor="wizard-video-file" className="mb-3 block font-semibold">Select video to upload (max 1,000 MB)</label>
        <input id="wizard-video-file" type="file" accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov" disabled={uploading || !capabilities?.features.upload} onChange={(event) => selectFile(event.target.files?.[0] ?? null)} className="neon-input" />
        {file && <p className="mt-3 text-sm">{file.name} · {(file.size / 1_000_000).toFixed(1)} MB</p>}
        {error && <p role="alert" className="mt-3 text-sm" style={{ color: "var(--error-text)" }}>{error}</p>}
        {uploading && <p role="status" className="mt-3 text-sm">Uploading: {progress ?? 0}%</p>}
        <button type="button" onClick={upload} disabled={!file || uploading || !capabilities?.features.upload} className="neon-button neon-button-primary mt-4">{videoAsset ? "Replace video" : "Upload"}</button>
      </section>
      {videoAsset && <section className="neon-panel mt-6 rounded-3xl p-7">
        <h2 className="font-display text-xl font-semibold">Preview</h2>
        <p className="mt-2 text-sm text-soft">{videoAsset.file_name}</p>
        <div className="relative mx-auto mt-4 aspect-[9/16] w-full max-w-[360px] overflow-hidden rounded-lg bg-slate-900" aria-label="Video preview with text">
          <video key={videoAsset.asset_id} controls preload="metadata" onLoadedMetadata={(event) => { const value = event.currentTarget.duration; if (Number.isFinite(value) && value > 0 && duration === null) { setDuration(value); setTimings(defaultWizardTimings(value)); } }} src={videoAsset.preview_url} className="absolute inset-0 h-full w-full object-cover" />
          {([ ["hookTitle", "Hook"], ["hookDescription", "Main Text"], ["watermark", "CTA"] ] as const).map(([key, label]) => (
            <div key={key} role="slider" tabIndex={0} aria-label={`${label} vertical position`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={config[key].yPercent} className="absolute inset-x-0 z-10 -translate-y-1/2 cursor-ns-resize touch-none select-none" style={{ top: `${config[key].yPercent}%` }}
              onPointerDown={(event) => { dragging.current = key; event.currentTarget.setPointerCapture(event.pointerId); }}
              onPointerMove={(event) => moveLayer(event, key)}
              onPointerUp={(event) => { dragging.current = null; event.currentTarget.releasePointerCapture(event.pointerId); }}
              onKeyDown={(event) => { if (event.key === "ArrowUp" || event.key === "ArrowDown") { event.preventDefault(); const delta = event.key === "ArrowUp" ? -1 : 1; setConfig({ ...config, [key]: { ...config[key], yPercent: Math.max(0, Math.min(100, config[key].yPercent + delta)) } }); } }}>
              <PreviewText value={config[key]} label={label} />
            </div>
          ))}
        </div>
        <p className="mt-3 text-center text-xs text-muted">Drag text up or down to position it. Final timing is set below.</p>
      </section>}
      {videoAsset && duration && timings && (
        <section className="neon-panel mt-6 rounded-3xl p-7">
          <h2 className="font-display text-xl">Text timing (seconds)</h2>
          <div className="mt-4 space-y-4">
            {([ ["hookTitle", "Hook"], ["hookDescription", "Main Text"], ["watermark", "CTA"] ] as const).map(([key, label]) => (
              <div key={key} className="grid grid-cols-[6rem_minmax(0,1fr)_minmax(0,1fr)] items-end gap-3 sm:grid-cols-[6rem_11rem_11rem]">
                <span className="pb-3">{label}</span>
                {(["start", "end"] as const).map(bound => (
                  <label key={bound} className="block min-w-0">
                    <span className="mb-1 block capitalize">{bound}</span>
                    <input className="neon-input" type="number" min="0" max={duration} step="0.01" value={timings[key][bound]} onChange={event => setTimings({ ...timings, [key]: { ...timings[key], [bound]: Number(event.target.value) } })} />
                  </label>
                ))}
              </div>
            ))}
          </div>
          <p className="mt-3 text-xs text-muted">Video duration: {duration.toFixed(2)} seconds. Layers may overlap.</p>
        </section>
      )}
      {videoAsset && (
        <section className="neon-panel mt-6 rounded-3xl p-7">
          <h2 className="font-display text-xl">Vertical position</h2>
          <p className="mt-1 text-xs text-muted">Drag text on the video, use arrow keys, or set a percentage below.</p>
          <div className="mt-4 space-y-3">
            {([ ["hookTitle", "Hook"], ["hookDescription", "Main Text"], ["watermark", "CTA"] ] as const).map(([key, label]) => (
              <label key={key} className="grid grid-cols-[6rem_minmax(0,11rem)_auto] items-center gap-3">
                <span>{label}</span>
                <input className="neon-input min-w-0" type="number" min={0} max={100} step={1} value={config[key].yPercent} onChange={event => setConfig({ ...config, [key]: { ...config[key], yPercent: Number(event.target.value) } })} />
                <span>% from top</span>
              </label>
            ))}
          </div>
        </section>
      )}
      <div className="mt-6 flex justify-between"><Link href="/post-wizard" className="neon-button neon-button-ghost">Back</Link>{((videoAsset && duration && timings) || demo) && <Link href="/post-wizard/step-3" className="neon-button neon-button-primary">Continue</Link>}</div>
    </div>
  );
}
