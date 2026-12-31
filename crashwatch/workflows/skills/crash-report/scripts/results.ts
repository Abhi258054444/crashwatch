// What yok checks before it accepts the crash-report stage. CrashWatch leaves out an entry that it cannot read.
import { dirname, join } from "node:path";
import * as z from "zod";

export const schemas = { "crash-report.output.v1": z.object({ done: z.literal(true) }) };

const Results = z.array(
  z
    .object({
      issue: z.string().min(1),
      result: z.enum(["already_fixed", "not_fixed", "proven", "simple", "not_proven"]),
      cause: z.string(),
      commit: z.string(),
      tried: z.string(),
      logs: z.array(z.string()),
      note: z.string(),
    })
    .refine((r) => ["already_fixed", "not_fixed"].includes(r.result) || /^[0-9a-f]{40,64}$/.test(r.commit), {
      message: "a fixed crash needs the full hash of its commit",
    }),
);

const failed = (message: string) => ({ pass: false, findings: [{ message }] });
const json = (path: string) => Bun.file(path).json().catch(() => null);

type Input = { artifacts: { type: string; path?: string }[] };

export const checkResults = async ({ artifacts }: Input) => {
  const path = artifacts.find((artifact) => artifact.type === "crash-results")?.path;
  if (!path) return failed("pass artifacts/crash-results.json with --artifact");
  const read = Results.safeParse(await json(path));
  if (!read.success) return failed(`crash-results.json is not the list that the skill describes: ${z.prettifyError(read.error)}`);
  const issues = read.data.map((r) => r.issue).sort();
  const causes = await json(join(dirname(path), "causes.json"));
  // Without a readable causes.json the report must still be possible.
  const wanted = Array.isArray(causes) ? causes.map((c) => c?.issue).sort() : [...new Set(issues)];
  if (issues.length === 0 || issues.join("\n") !== wanted.join("\n")) return failed("crash-results.json needs exactly one entry for each crash in causes.json");
  return { pass: true, findings: [] };
};
