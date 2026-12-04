import { redirect } from "next/navigation";

/** The app starts at the workflows list; that page sends a signed-out visitor to the login page. */
export default function HomePage(): never {
  redirect("/workflows");
}
