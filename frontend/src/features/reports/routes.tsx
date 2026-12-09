import type { FeatureRoute } from "../../app/types";
import { ReportsPage } from "./ReportsPage";

export const routes: FeatureRoute[] = [{ path: "/reports", label: { ar: "التقارير", en: "Reports" }, order: 7, section: "work", nav: "tab", element: <ReportsPage /> }];
