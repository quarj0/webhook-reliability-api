import { DashboardRoutingPreview } from "../dashboard-routing-preview";

export function SandboxRouting({
  transformInputJson, setTransformInputJson, transformEnvelopeMode, setTransformEnvelopeMode,
  transformTopicRename, setTransformTopicRename,
}) {
  return <DashboardRoutingPreview input={transformInputJson} mode={transformEnvelopeMode}
    topic={transformTopicRename} onInput={setTransformInputJson} onMode={setTransformEnvelopeMode}
    onTopic={setTransformTopicRename} />;
}
