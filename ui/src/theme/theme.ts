import { Theme, createTheme } from "@mui/material/styles";
import { buttonComponent } from "./button";

export const createLocalTheme = (outerTheme: Theme): Theme =>
  createTheme(outerTheme, {
    components: {
      ...buttonComponent(outerTheme),
    },
  });
