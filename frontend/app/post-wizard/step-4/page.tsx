import Link from "next/link";

export default function PostCreationWizardStep4() {
  return <div className="mx-auto w-full max-w-6xl">
    <p className="text-sm font-semibold uppercase tracking-[0.25em] text-soft">Post Creation Wizard · Step 4</p>
    <h1 className="mt-2 font-display text-3xl font-semibold sm:text-4xl">Generate and Export</h1>
    <section className="neon-panel mt-6 rounded-3xl p-7">
      <p className="text-muted">Generation and export controls are coming in a later step.</p>
    </section>
    <nav aria-label="Wizard steps" className="mt-6"><Link href="/post-wizard/step-3" className="neon-button neon-button-ghost">Back to Review</Link></nav>
  </div>;
}
