import type { Metadata } from "next";
import { EvalView } from "@/components/EvalView";

export const metadata: Metadata = { title: "Results · Lookout" };

export default function EvaluationPage() {
  return <EvalView />;
}
