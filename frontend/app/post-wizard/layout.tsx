import { PostCreationWizardProvider } from "@/components/postCreationWizard/PostCreationWizardContext";

export default function PostWizardLayout({ children }: { children: React.ReactNode }) {
  return <PostCreationWizardProvider>{children}</PostCreationWizardProvider>;
}
