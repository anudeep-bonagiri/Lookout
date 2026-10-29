import type { Metadata } from "next";
import { ScanView } from "@/components/ScanView";

export const metadata: Metadata = { title: "Check a message · Lookout" };

export default function CheckPage() {
  return <ScanView />;
}
