import type {Metadata} from "next";
import {sessionToken} from "@/lib/session";
import CliAuthorize from "./authorize-client";
export const dynamic="force-dynamic";
export const metadata:Metadata={title:"Authorize Hookstride CLI",robots:{index:false,follow:false},referrer:"no-referrer"};
export default async function Page(){
  // Merely decrypts the existing signed cookie. It grants no permissions and
  // the code inspection/decision still require live backend authorization.
  return <CliAuthorize signedIn={!!await sessionToken()}/>;
}
