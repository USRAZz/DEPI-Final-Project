import type { FeatureRoute } from "../../app/types";
import { BillingPage } from "./BillingPage";

export const routes: FeatureRoute[] = [
  { path: "/billing", label: { ar: "الباقة والفواتير", en: "Plan & billing" }, order: 21, section: "settings", nav: "menu", roles: ["admin"], element: <BillingPage /> },
];
