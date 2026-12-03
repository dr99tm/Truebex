import type { Metadata } from "next";
import { VerifyEmailForm } from "@/components/auth/VerifyEmailForm";
import { EMAIL_VERIFY } from "@/lib/constants";

// A private page reached from a verification e-mail: noindex, no canonical
// (PF13b), never in the sitemap, and no Footer, so no analytics beacon loads
// beside the token in the fragment.
export const metadata: Metadata = {
  title: EMAIL_VERIFY.metaTitle,
  description: EMAIL_VERIFY.metaDescription,
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function VerifyEmailPage() {
  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-24">
      <VerifyEmailForm />
    </main>
  );
}
