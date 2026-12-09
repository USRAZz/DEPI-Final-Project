import type { ReactElement } from "react";
import type { Role } from "../api/types";

export type Lang = "ar" | "en";

/** Every feature folder exports `routes: FeatureRoute[]` from its routes.tsx. */
export type FeatureRoute = {
  path: string;
  label: Record<Lang, string>;
  element: ReactElement;
  /** Only these roles see the page (sidebar and route). Omitted = every signed-in user. */
  roles?: Role[];
  /** Reachable without signing in (sign-in, sign-up). Public pages render without the app shell. */
  public?: boolean;
  /** Sidebar link for a path with parameters. Without it, such a route stays out of the sidebar. */
  navTo?: string;
  /** Sidebar position, lowest first. Routes without one come last. */
  order?: number;
  /** Sidebar group: main work, control, settings. */
  section?: "work" | "control" | "settings";
  /** Kept out of the sidebar even without parameters. */
  hidden?: boolean;
  /** Where the page sits in the shell: a top-bar tab, the user menu, or nowhere (reached from other pages). */
  nav?: "tab" | "menu" | "none";
  /** With nav "menu": these roles get it as a top-bar tab instead. */
  tabRoles?: Role[];
  /** Other paths that light up this tab (Approvals lives under Payments). */
  activeFor?: string[];
};
