import released from "@/data/changelog-released.json";
import development from "@/data/changelog-development.json";
import { createChangelog } from "./changelog-policy";

export type { ChangelogEntry } from "./changelog-policy";

export const changelogForOrigin = createChangelog(released, development);
