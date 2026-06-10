import type { SvgIconProps } from "@mui/material";

export interface SideBarProps {
  title: string;
  icon?: React.ElementType<SvgIconProps>;
  preview?: boolean;
  disabled?: boolean;
  hidden?: boolean;
}

export type AppRoute = {
  name: string;
  path: string;
  element: React.ReactElement;
  sideBarProps?: SideBarProps;
  children?: AppRoute[];
};
