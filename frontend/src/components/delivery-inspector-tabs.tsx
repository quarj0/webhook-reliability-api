export const deliveryInspectorSections = ["Request", "Response", "Attempts", "Overview"] as const;
export type DeliveryInspectorSection = (typeof deliveryInspectorSections)[number];

export function DeliveryInspectorTabs({
  section,
  onChange,
}: {
  section: DeliveryInspectorSection;
  onChange: (section: DeliveryInspectorSection) => void;
}) {
  return (
    <nav className="inspector-detail-tabs" aria-label="Delivery detail sections">
      {deliveryInspectorSections.map((item) => (
        <button key={item} type="button" aria-pressed={item === section} onClick={() => onChange(item)}>
          {item}
        </button>
      ))}
    </nav>
  );
}
