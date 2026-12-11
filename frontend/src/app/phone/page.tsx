import type { Metadata } from "next";
import { PhoneDemo } from "./PhoneDemo";

export const metadata: Metadata = {
  title: "Sathi on any phone · OushodhSathi on Banglalink Applink",
  description:
    "An older person with a basic phone uses OushodhSathi by USSD and SMS through Banglalink Applink: today's medicines, the daily check-in, a check before buying, and a caregiver alert after two missed doses.",
};

export default function Page() {
  return <PhoneDemo />;
}
