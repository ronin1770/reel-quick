import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import Step2 from "../app/post-wizard/step-2/page";
import Step4 from "../app/post-wizard/step-4/page";
import { createDefaultConfig } from "../components/postCreationWizard/config";

const config = createDefaultConfig();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("next/link", () => ({ default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a> }));
vi.mock("../components/postCreationWizard/PostCreationWizardContext", () => ({ usePostCreationWizard: () => ({ config, videoAsset: null, duration: null, timings: null }) }));
vi.mock("../components/postCreationWizard/useReelCapabilities", () => ({ useReelCapabilities: () => ({ demo_site: true, features: { upload: false, render: false, noise_reduction: false, mcp: false } }) }));

describe("demo wizard", () => {
  it("shows static preview and disables upload", () => {
    render(<Step2 />);
    expect(screen.getByLabelText("Demo portrait video preview").getAttribute("src")).toBe("/demo-portrait.mp4");
    expect((screen.getByRole("button", { name: "Upload" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Demo Mode/)).toBeTruthy();
  });
  it("disables rendering and denoising", () => {
    render(<Step4 />);
    expect((screen.getByRole("button", { name: "Generate Video" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("checkbox") as HTMLInputElement).disabled).toBe(true);
  });
});
