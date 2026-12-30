export function ReplayTriggerHelp({ scheduled }: { scheduled: boolean }) {
  return <p className="basis-full font-sans text-xs leading-5 text-zinc-400" role="status">
    {scheduled
      ? "Best for occasional traffic. Hookstride checks for due failures even when no new deliveries succeed. Repeated failures wait longer between attempts."
      : "Best for steady traffic. A successful delivery to this destination can trigger one due replay. Without a new success, recovery waits."}
    {" "}The cap limits automatic replays per event, separate from regular retries.
  </p>;
}
