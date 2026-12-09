import type { FeatureRoute } from "../../app/types";
import { PaymentApprovalPage } from "./PaymentApprovalPage";
import { PaymentsPage } from "./PaymentsPage";

export const routes: FeatureRoute[] = [
  { path: "/payments", label: { ar: "المدفوعات", en: "Payments" }, order: 2, section: "work", nav: "tab", activeFor: ["/approvals"], element: <PaymentsPage /> },
  { path: "/payments/:requestId", label: { ar: "طلب دفع", en: "Payment request" }, element: <PaymentApprovalPage /> },
];
