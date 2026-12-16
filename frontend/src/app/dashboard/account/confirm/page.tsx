import { redirect } from "next/navigation";

export default function RetiredDashboardDeletionConfirmation() {
  redirect("/account/deletion/confirm");
}
