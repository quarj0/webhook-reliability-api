/** Independent UI preview boundary. No requests to existing Hookstride APIs. */
type Method = 'GET' | 'POST' | 'DELETE' | 'PATCH' | 'PUT';
type RequestOptions = { method?: Method; body?: string };
export class BackendNotConnectedError extends Error {
  readonly status = 503;
  constructor(readonly path: string) { super('New dashboard backend is not connected'); }
}
export const hookstrideApi = {
  async request(path: string, _options: RequestOptions = {}): Promise<never> {
    void _options;
    throw new BackendNotConnectedError(path);
  },
  replayEvent(projectId: string, eventId: string) {
    return this.request(`/api/projects/${projectId}/events/${eventId}/replay`, { method: 'POST' });
  },
  deleteProject(projectId: string) {
    return this.request(`/api/projects/${projectId}`, { method: 'DELETE' });
  },
  requestEmailChange(email: string) {
    return this.request('/api/account/email-change', { method: 'POST', body: JSON.stringify({ email }) });
  },
  deleteAccount(confirmation: string) {
    return this.request('/api/account', { method: 'DELETE', body: JSON.stringify({ confirmation }) });
  },
};
