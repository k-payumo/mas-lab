import { PageWithTitle, MasTable } from "@/components";
import { Box, Stack, Typography, useTheme } from "@mui/material";

const Applications = () => {
  const theme = useTheme();

  return (
    <Box>
      <PageWithTitle
        title={
          <Typography
            variant={"h5"}
            sx={{ color: theme.palette.vars.interactivePrimaryDefaultDefault }}
          >
            Applications
          </Typography>
        }
      >
        <Stack direction={"column"} sx={{ gap: "24px" }}>
          <MasTable />
        </Stack>
      </PageWithTitle>
    </Box>
  );
};

export default Applications;
