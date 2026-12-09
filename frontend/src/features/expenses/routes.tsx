import type { FeatureRoute } from "../../app/types";
import { ExpensesPage } from "./ExpensesPage";

// Every signed-in employee can claim an expense back (Beta: expense reimbursement from a receipt photo).
export const routes: FeatureRoute[] = [
  { path: "/expenses", label: { ar: "مصروفاتي", en: "My expenses" }, order: 6, section: "work", nav: "menu", element: <ExpensesPage /> },
];
