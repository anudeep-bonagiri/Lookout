import type { Metadata } from "next";
import { ConsoleView } from "@/components/ConsoleView";

export const metadata: Metadata = { title: "Fraud console · Lookout" };

export default function ConsolePage() {
  return <ConsoleView />;
}
