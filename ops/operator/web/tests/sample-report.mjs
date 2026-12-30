export function sampleReport(days=1) {
  const daily=Array.from({length:days},(_,i)=>({date:`2026-12-${String(i+1).padStart(2,'0')}`,accepted:29,delivered:25,failed:1,recovered:0}));
  return {days,start:'2026-12-01T00:00:00Z',as_of:'2026-12-21T10:00:00Z',retention_days:7,test_workspaces_excluded:2,delivery:{accepted:29*days,delivered:25*days,failed:days,recovered:0,waiting:3*days,success_rate:96.15,queue:{due:1,scheduled:2,delivering:1,expired:0,oldest_due_seconds:15},daily},growth:{signups:2,new_workspaces:1,active_workspaces:3,activated_workspaces:1},billing:{charges_minor:2400,refunds_minor:0,refunds_for_review:1,team_expiring:0,flex_remaining:17},support:{open:3,urgent:1},operations:{service:{state:'operational',checks:{database:true,cache:true,delivery_pipeline:true}},backup:{state:'unknown',verified_at:null}}};
}


export function sampleLegacyDelivery(days=7) {
  return {
    days,start:'2026-12-01T00:00:00Z',as_of:'2026-12-07T20:00:00Z',
    window_basis:'accepted_at',coverage:'legacy_django_production_excluding_go_handoffs',go:{available:false,report:null},
    queue:{due:2,scheduled:1,delivering:0,expired:0,oldest_due_seconds:30},queue_lower_bound:null,
    failed_count:1,failed_count_lower_bound:null,next_page:null,
    failed_deliveries:[{
      eventId:'00000000-0000-4000-8000-000000000001',
      workspaceId:'00000000-0000-4000-8000-000000000002',
      projectId:'00000000-0000-4000-8000-000000000003',
      destinationId:'00000000-0000-4000-8000-000000000004',
      attempts:2,httpStatus:503,lastAttemptAt:'2026-12-01T01:01:00Z',
      failure:'The receiver reported a server failure.',
    }],
  };
}
