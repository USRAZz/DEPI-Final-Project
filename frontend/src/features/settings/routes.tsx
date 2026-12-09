import type { FeatureRoute } from "../../app/types";
import { SettingsPage } from "./SettingsPage";

export const routes: FeatureRoute[] = [
  { path: "/settings", label: { ar: "الإعدادات", en: "Settings" }, order: 20, section: "settings", nav: "menu", element: <SettingsPage /> },
];
