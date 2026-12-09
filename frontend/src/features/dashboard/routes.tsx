import type { FeatureRoute } from "../../app/types";
import { DashboardPage } from "./DashboardPage";

export const routes: FeatureRoute[] = [{ path: "/", label: { ar: "الرئيسية", en: "Home" }, order: 0, section: "work", nav: "tab", element: <DashboardPage /> }];
