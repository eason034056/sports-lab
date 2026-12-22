import * as navigation from "next/navigation";

export const navigationState = (
  navigation as unknown as { navigationState: { pathname: string; search: string } }
).navigationState;
