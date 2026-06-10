import Tooltip, { type TooltipProps } from "@mui/material/Tooltip";
import { sideBarTooltip } from "./styles";
import { useTheme } from "@mui/material";

export type SideBarTooltipProps = TooltipProps;

export default function CustomTooltip(props: SideBarTooltipProps) {
  const theme = useTheme();
  return (
    <Tooltip {...props} sx={sideBarTooltip(theme)}>
      {props.children}
    </Tooltip>
  );
}
