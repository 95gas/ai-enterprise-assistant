import { ReactNode } from "react";
import { RouteObject } from "react-router-dom";

type RouteHandle = {
  getPageName: (data: unknown) => ReactNode
  // getPageIcon?: (data: unknown) => ReactNode
  getPageSidebar?: (data: unknown) => {group: string, icon: ReactNode}
  // revalidatorState type might change with updates to react-router as i'm not able to import the type from react-router-dom
  getPageActions?: (data: unknown, open: boolean, revalidatorState: "idle" | "loading") => ReactNode
}

type RouteFields = Omit<RouteObject, "children" | "handle" | "index">

export type Route =
  | (RouteFields & { index?: false, children?: Route[], handle?: RouteHandle })
  | (RouteFields & { index: true, children?: never, handle?: RouteHandle })