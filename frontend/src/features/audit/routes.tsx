import type { FeatureRoute } from "../../app/types";
import { AuditPage } from "./AuditPage";

export const routes: FeatureRoute[] = [
  { path: "/audit", label: { ar: "سجل المراجعة", en: "Audit log" }, order: 11, section: "control", roles: ["admin", "approver", "accountant"], element: <AuditPage /> },
];
