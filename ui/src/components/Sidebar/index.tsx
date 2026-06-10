import { Box, Drawer, Stack, useTheme } from "@mui/material";
import { SideBarItemList } from "./SideBarItemList";
import { sideBarDrawerStyle, sideBarPaperStyle } from "./styles";

export const Sidebar = () => {
  const theme = useTheme();

  return (
    <Box sx={sideBarDrawerStyle()}>
      <Drawer
        variant="permanent"
        anchor="left"
        slotProps={{
          paper: {
            sx: sideBarPaperStyle(theme),
          },
        }}
        sx={sideBarDrawerStyle()}
        data-testid="sidebar"
      >
        <Stack direction="column" sx={{ gap: "16px", height: "100%" }}>
          <SideBarItemList />
        </Stack>
      </Drawer>
    </Box>
  );
};
