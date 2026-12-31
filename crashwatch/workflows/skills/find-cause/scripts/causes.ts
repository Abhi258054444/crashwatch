// What yok checks before it accepts the find-cause stage.
import * as z from "zod";

export const schemas = {
  "find-cause.output.v1": z
    .object({ fix: z.boolean(), base: z.string(), task: z.string() })
    .refine((reply) => !reply.fix || (/^[0-9a-f]{40,64}$/.test(reply.base) && reply.task.trim() !== ""), {
      message: "with fix: true, base is a full commit hash and task says what to fix",
    }),
};

const Causes = z
  .array(
    z.object({
      issue: z.string().min(1),
      fix: z.boolean(),
      already_fixed: z.boolean(),
      cause: z.string(),
      plan: z.string(),
      steps: z.string(),
      logs: z.array(z.string()),
      note: z.string(),
    }),
  )
  .min(1, "every crash in the crash file needs an entry");

const failed = (message: string) => ({ pass: false, findings: [{ message }] });

type Input = { output: any; artifacts: { type: string; path?: string }[] };

export const checkCauses = async ({ output, artifacts }: Input) => {
  const path = artifacts.find((artifact) => artifact.type === "causes")?.path;
  if (!path) return failed("pass artifacts/causes.json with --artifact");
  const read = Causes.safeParse(await Bun.file(path).json().catch(() => null));
  if (!read.success) return failed(`causes.json is not the list that the skill describes: ${z.prettifyError(read.error)}`);
  const causes = read.data;
  if (new Set(causes.map((c) => c.issue)).size < causes.length) return failed("causes.json has two entries for one crash");
  if (causes.some((c) => c.fix && c.already_fixed)) return failed("a crash that is already fixed has fix: false");
  if (causes.some((c) => c.fix) !== output?.fix) return failed("the reply's fix is true exactly when an entry of causes.json has fix: true");
  return { pass: true, findings: [] };
};
