import { describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { useEffect, useState } from "react";
import Step1 from "../app/post-wizard/page";
import Step2 from "../app/post-wizard/step-2/page";
import AppNavigation from "../components/AppNavigation";
import { PostCreationWizardProvider } from "../components/postCreationWizard/PostCreationWizardContext";

let navigate: (path: string) => void = () => {};
let currentPath = "/post-wizard";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: (path: string) => navigate(path) }), usePathname: () => currentPath }));
vi.mock("next/link", () => ({ default: ({ href, children, ...props }: React.ComponentProps<"a">) => <a href={href} {...props} onClick={(event) => { event.preventDefault(); navigate(String(href)); }}>{children}</a> }));
function WizardHarness() {
  const [path, setPath] = useState("/post-wizard");
  useEffect(() => { navigate = setPath; }, []);
  return <PostCreationWizardProvider>{path === "/post-wizard" ? <Step1 /> : <Step2 />}</PostCreationWizardProvider>;
}
describe("post creation wizard", () => {
  it("marks the wizard navigation item active", () => {
    currentPath = "/post-wizard";
    const view = render(<AppNavigation />);
    expect(screen.getByRole("link", { name: "Post Wizard" }).getAttribute("aria-current")).toBe("page");
    view.unmount();
    currentPath = "/post-wizard/step-2";
    render(<AppNavigation />);
    expect(screen.getByRole("link", { name: "Post Wizard" }).getAttribute("aria-current")).toBe("page");
  });

  it("validates, navigates, and restores independent choices", () => {
    const view = render(<WizardHarness />);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("alert").textContent).toContain("Hook Title is required");
    expect(screen.getByLabelText("Hook Title *")).toBe(document.activeElement);
    fireEvent.change(screen.getByLabelText("Hook Title *"), { target: { value: "  Reel title  " } });
    fireEvent.change(view.container.querySelector("#post-wizard-hookTitle-font")!, { target: { value: "FreeSerif" } });
    fireEvent.change(view.container.querySelector("#post-wizard-watermark-size")!, { target: { value: "48" } });
    fireEvent.change(view.container.querySelector("#post-wizard-hookDescription-color")!, { target: { value: "#FFFF00" } });
    expect((view.container.querySelector("#post-wizard-hookDescription-font") as HTMLSelectElement).value).toBe("FreeSans");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("heading", { name: "Video upload" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Preview" })).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "Back" }));
    expect((screen.getByLabelText("Hook Title *") as HTMLInputElement).value).toBe("Reel title");
    expect((view.container.querySelector("#post-wizard-hookTitle-font") as HTMLSelectElement).value).toBe("FreeSerif");
    expect((view.container.querySelector("#post-wizard-watermark-size") as HTMLSelectElement).value).toBe("48");
    expect((view.container.querySelector("#post-wizard-hookDescription-color") as HTMLSelectElement).value).toBe("#FFFF00");
  });
});
