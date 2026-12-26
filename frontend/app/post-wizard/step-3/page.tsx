"use client";

import Link from "next/link";
import { useReelCapabilities } from "@/components/postCreationWizard/useReelCapabilities";
import { usePostCreationWizard } from "@/components/postCreationWizard/PostCreationWizardContext";
import type { TextStyle } from "@/components/postCreationWizard/config";
import type { CSSProperties } from "react";

function PencilLink({ label }: { label: string }) {
  return <Link href="/post-wizard" aria-label={`Edit ${label}`} title={`Edit ${label}`} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-white/70 bg-white/90 text-black shadow-sm transition hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white">
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4"><path d="M12 20h9" /><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L9 17l-4 1 1-4Z" /></svg>
  </Link>;
}

function OverlayText({ label, value }: { label: string; value: TextStyle }) {
  const style: CSSProperties = {
    fontFamily: `"${value.fontFamily}", sans-serif`,
    fontSize: `${value.fontSize}px`,
    color: value.fontColor,
    fontWeight: 700,
    textShadow: "0 2px 5px #000, 0 0 12px #000",
  };
  return <div className="flex min-w-0 max-w-full items-start justify-center gap-1 px-2 text-center">
    <span className="min-w-0 break-words whitespace-pre-wrap leading-tight" style={style}>{value.text || label}</span>
    <PencilLink label={label} />
  </div>;
}

export default function PostCreationWizardStep3() {
  const capabilities = useReelCapabilities();
  const { config, videoAsset } = usePostCreationWizard();
  return <div className="mx-auto w-full max-w-6xl">
    <div>
      <p className="text-sm font-semibold uppercase tracking-[0.25em] text-soft">Post Creation Wizard · Step 3</p>
      <h1 className="mt-2 font-display text-3xl font-semibold">Preview</h1>
    </div>
    <div className="mx-auto mt-8 w-full max-w-[300px] sm:mt-10 sm:max-w-[360px]">
      <div className="relative aspect-[9/16] w-full overflow-hidden rounded-lg bg-slate-900 shadow-xl" aria-label="Approximate reel preview">
        {capabilities?.demo_site ? <video controls preload="metadata" src="/demo-portrait.mp4" className="absolute inset-0 h-full w-full object-cover" aria-label="Demo portrait video preview" /> : videoAsset ? <video key={videoAsset.asset_id} controls preload="metadata" src={videoAsset.preview_url} className="absolute inset-0 h-full w-full object-cover" aria-label="Source video preview" /> : <div className="absolute inset-0 flex items-center justify-center px-12 text-center text-sm text-white/80">No video selected</div>}
        {([ ["hookTitle", "Hook"], ["hookDescription", "Main Text"], ["watermark", "CTA"] ] as const).map(([key, label]) => (
          <div key={key} className="pointer-events-auto absolute inset-x-0 z-10 -translate-y-1/2" style={{ top: `${config[key].yPercent}%` }}>
            <OverlayText label={label} value={config[key]} />
          </div>
        ))}
        <Link href="/post-wizard/step-2" className="absolute left-1/2 top-1/2 z-10 -translate-x-1/2 -translate-y-1/2 rounded-md border border-slate-900 bg-white px-4 py-2 text-sm font-semibold whitespace-nowrap text-slate-950 shadow-lg hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white">Change Video</Link>
      </div>
      <p className="mt-3 text-center text-xs text-muted">Approximate preview — final rendering not applied.</p>
    </div>
    <nav aria-label="Wizard steps" className="mx-auto mt-8 flex max-w-3xl flex-wrap justify-between gap-3"><Link href="/post-wizard/step-2" className="neon-button neon-button-ghost">Back</Link><Link href="/post-wizard/step-4" className="neon-button neon-button-primary">Continue</Link></nav>
  </div>;
}
