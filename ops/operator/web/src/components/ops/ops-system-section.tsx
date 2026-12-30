'use client';

import React from 'react';
import { timeFmt } from './ops-format';
import { Panel, StatusPill } from './ops-primitives';
import type { OpsOverviewSnapshot } from './ops-types';

export function OpsSystemSection({
  operations,
  backupAgeMin,
  backupApproaching,
}: {
  operations: OpsOverviewSnapshot['operations'];
  backupAgeMin: number | null;
  backupApproaching: boolean;
}) {
  return (
    <div className="grid gap-4">
      <div className="grid gap-3 md:grid-cols-3">
        {[
          ['Database', operations.service.checks.database, 'PostgreSQL primary & pool'],
          ['Cache', operations.service.checks.cache, 'Redis rate limits & sessions'],
          ['Delivery worker', operations.service.checks.delivery_pipeline, 'Outbound HTTP dispatcher'],
        ].map(([name, ok, desc]) => (
          <Panel key={String(name)} className="grid gap-2 p-4">
            <div className="flex items-center justify-between gap-2">
              <strong className="text-sm">{name}</strong>
              <StatusPill tone={ok === true ? 'emerald' : ok === false ? 'rose' : 'default'}>{ok === true ? 'Passing' : ok === false ? 'Failed' : 'Unavailable'}</StatusPill>
            </div>
            <span className="text-xs text-zinc-500">{desc}</span>
          </Panel>
        ))}
      </div>

      <Panel>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
          <div>
            <h2 className="m-0 text-xs font-semibold">Encrypted R2 backup verification</h2>
            <p className="m-0 text-xs text-zinc-500">Daily backup verification marker. Overdue cutoff: 27 hours. Restore tests are separate.</p>
          </div>
          <StatusPill tone={operations.backup.state === 'verified' ? (backupApproaching ? 'amber' : 'emerald') : operations.backup.state === 'overdue' ? 'rose' : 'default'}>
            {operations.backup.state === 'verified' ? (backupApproaching ? 'Approaching overdue' : 'Verified') : operations.backup.state}
          </StatusPill>
        </div>
        <dl className="m-0">
          {[
            ['Verification state', operations.backup.state],
            ['Last verified at', operations.backup.verified_at ? `${timeFmt.format(new Date(operations.backup.verified_at))} UTC` : '—'],
            ['Age', backupAgeMin != null ? `${backupAgeMin} min` : '—'],
            ['Overdue cutoff', '27 hours'],
          ].map(([k, v]) => (
            <div key={k} className="flex justify-between border-b border-zinc-800/70 px-4 py-2.5 text-[13px] last:border-b-0">
              <dt className="text-zinc-400">{k}</dt>
              <dd className="m-0 font-mono font-semibold">{v}</dd>
            </div>
          ))}
        </dl>
      </Panel>
    </div>
  );
}
