import type { FeatureRoute } from "../../app/types";
import { AgentPage } from "./AgentPage";

export const routes: FeatureRoute[] = [{ path: "/assistant", label: { ar: "المساعد", en: "Assistant" }, order: 5, section: "work", nav: "none", element: <AgentPage /> }];
