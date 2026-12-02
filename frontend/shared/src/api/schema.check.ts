// Compile-time check that the generated API types are usable (task 2.2 Check).
import type { paths, Schema } from "./index";

type SourceOut = Schema<"SourceOut">;
type ListDocuments =
  paths["/api/admin/documents"]["get"]["responses"]["200"]["content"]["application/json"];

export const exampleSource: Pick<SourceOut, "name" | "pii_policy"> = {
  name: "Uploads",
  pii_policy: "review",
};
export const exampleTotal: ListDocuments["total"] = 0;
