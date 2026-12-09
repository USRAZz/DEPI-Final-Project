import type { FeatureRoute } from "../../app/types";
import { BankChangePage } from "./BankChangePage";
import { VendorsPage } from "./VendorsPage";

export const routes: FeatureRoute[] = [
  { path: "/vendors", label: { ar: "الموردين", en: "Vendors" }, order: 4, section: "work", nav: "tab", element: <VendorsPage /> },
  { path: "/vendors/:vendorId/bank-change", label: { ar: "تغيير الحساب البنكي", en: "Bank account change" }, element: <BankChangePage /> },
];
