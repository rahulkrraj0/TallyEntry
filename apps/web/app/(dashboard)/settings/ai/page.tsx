import type { Metadata } from "next";

import { AiSettingsView } from "@/features/ai-assistant/ai-settings-view";

export const metadata: Metadata = { title: "AI & Credits" };

export default function AiSettingsPage() {
  return <AiSettingsView />;
}
