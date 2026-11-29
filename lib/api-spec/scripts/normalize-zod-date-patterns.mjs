import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url));
const generatedPath = path.resolve(directory, "../../api-zod/src/generated/api.ts");
const source = await readFile(generatedPath, "utf8");

let normalizedCount = 0;
const normalized = source.replace(
  /zod\.coerce\.date\(\)\.regex\(([A-Za-z_$][\w$]*)\)/g,
  (_match, patternName) => {
    normalizedCount += 1;
    return `zod.union([zod.string().regex(${patternName}), zod.date()]).pipe(zod.coerce.date())`;
  },
);

if (/zod\.coerce\.date\(\)\.regex\(/.test(normalized)) {
  throw new Error("Generated Zod contains an unsupported regex constraint on a coerced date.");
}

if (normalizedCount > 0) {
  await writeFile(generatedPath, normalized);
}

console.info(`Normalized ${normalizedCount} generated date-time pattern schema(s).`);
