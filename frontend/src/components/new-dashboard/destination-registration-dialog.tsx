'use client';

import { X } from 'lucide-react';
import { useState, type FormEventHandler, type ReactNode } from 'react';

const methods = [
  { id: 'http', label: 'HTTP Push' },
  { id: 'polling', label: 'Polling Stream' },
] as const;

export function DestinationRegistrationDialog({ startPolling, children, pollingFields, capacityNotice, pollingAvailable = false, canCreate, onClose, onCreate }: {
  children: ReactNode;
  startPolling?: boolean;
  pollingFields?: ReactNode;
  capacityNotice?: ReactNode;
  pollingAvailable?: boolean;
  canCreate: boolean;
  onClose: () => void;
  onCreate: FormEventHandler<HTMLFormElement>;
}) {
  const [method, setMethod] = useState<'http' | 'polling'>(startPolling ? 'polling' : 'http');
  const polling = method === 'polling';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <form
        role="dialog"
        aria-modal="true"
        aria-label="Register Outbound Destination"
        className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
        onSubmit={(event) => {
          if ((polling && !pollingAvailable) || !canCreate) {
            event.preventDefault();
            return;
          }
          onCreate(event);
        }}
      >
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-zinc-100">Register Outbound Destination</h3>
          <button type="button" aria-label="Close destination dialog" onClick={onClose} className="text-zinc-500 hover:text-zinc-300 cursor-pointer">
            <X className="size-4" />
          </button>
        </div>
        <fieldset>
          <legend className="mb-2 text-xs text-zinc-400">Delivery method</legend>
          <div className="grid grid-cols-1 min-[500px]:grid-cols-2 gap-2">
            {methods.filter(method => !startPolling || method.id === "polling").map(({ id, label }) => (
              <label key={id} className={`flex min-h-10 cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-xs ${method === id ? 'border-indigo-500/60 bg-indigo-500/10 text-indigo-100' : 'border-zinc-800 bg-[#09090b] text-zinc-300'}`}>
                <input type="radio" name="delivery-method" value={id} checked={method === id}
                  onChange={() => setMethod(id)} aria-label={label}
                  aria-describedby={id === 'polling' ? 'polling-availability' : undefined}
                  className="size-3.5 shrink-0 accent-indigo-500"
                />
                <span>{label}</span>
                {id === 'polling' && <span id="polling-availability" className="ml-auto text-[10px] text-zinc-400">{pollingAvailable ? "Available" : "Unavailable"}</span>}
              </label>
            ))}
          </div>
        </fieldset>
        {polling ? pollingAvailable ? (
          <div className="space-y-3">
            {pollingFields}
            <p className="text-xs text-zinc-400">
              Your workers claim leased batches over HTTPS using consumer credentials. A default consumer group will be created when the stream is ready.
            </p>
          </div>
        ) : (
          <div role="status" className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 text-xs text-zinc-300 space-y-1.5">
            <p className="font-medium text-zinc-100">Polling Streams are currently unavailable for this project.</p>
            <p>Check again later or contact Support &amp; Docs if this continues.</p>
          </div>
        ) : children}
        {capacityNotice}
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer">
            Cancel
          </button>
          <button type="submit" disabled={(polling && !pollingAvailable) || !canCreate}
            className="px-4 py-1.5 rounded-lg bg-indigo-600 enabled:hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
          >
            Create Destination
          </button>
        </div>
      </form>
    </div>
  );
}
