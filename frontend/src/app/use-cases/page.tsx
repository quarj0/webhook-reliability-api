import { publicMetadata } from "@/lib/public-metadata";
import { PublicUseCasesIndex } from "@/components/public-use-cases";

export const metadata = publicMetadata(
  "Webhook use cases",
  "Practical examples for sending SaaS webhooks, receiving provider events and delivering business events.",
  "/use-cases",
);

export default function Page() {
  return <PublicUseCasesIndex />;
}
