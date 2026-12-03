import type { FeatureRoute } from "../../app/types";
import { LoginPage, SignupPage } from "./LoginPage";

export const routes: FeatureRoute[] = [
  { path: "/login", label: { ar: "تسجيل الدخول", en: "Sign in" }, element: <LoginPage />, public: true },
  { path: "/signup", label: { ar: "إنشاء حساب", en: "Create account" }, element: <SignupPage />, public: true },
];
