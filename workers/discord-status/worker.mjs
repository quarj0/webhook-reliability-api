import { DurableObject } from "cloudflare:workers";
import { pollStatus } from "./status.mjs";

export class StatusRelay extends DurableObject {
  async tick(scheduledTime) {
    if (this.inFlight) return "overlapping_tick";
    this.inFlight = pollStatus({
      scheduledTime,
      storage: this.ctx.storage,
      webhook: this.env.DISCORD_STATUS_WEBHOOK_URL,
    });
    try {
      return await this.inFlight;
    } finally {
      this.inFlight = null;
    }
  }
}

export default {
  async scheduled(event, env) {
    const status = await env.STATUS_RELAY.getByName("hookstride-status-v1").tick(event.scheduledTime);
    // Only outcome codes, never secrets, URLs, response bodies or incident content.
    if (status === "poll_failed" || status === "discord_failed" || status === "webhook_unconfigured") {
      console.warn("Discord status relay:", status);
    } else {
      console.log("Discord status relay:", status);
    }
  },
};
