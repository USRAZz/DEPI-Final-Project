import type { FeatureRoute } from "../../app/types";
import { SecurityPage } from "./SecurityPage";

export const routes: FeatureRoute[] = [
  { path: "/security", label: { ar: "الرقابة", en: "Control" }, order: 10, section: "control", nav: "menu", roles: ["admin"], tabRoles: ["admin"], activeFor: ["/audit"], element: <SecurityPage /> },
];
