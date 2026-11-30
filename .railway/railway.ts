import { defineRailway, github, project, service } from "railway/iac";
// This repository manages only its own resources in the environment. Other
// repositories export their own partial name.
// See https://docs.railway.com/infrastructure-as-code#multi-repo-projects
export const partial = "pokerthon";
export default defineRailway(() => {
  const pokerthon = service("pokerthon", {
    // Autodeploy main, only after the GitHub CI checks pass.
    source: github("inchyangv/pokerthon", { branch: "main", checkSuites: true }),
    build: { buildEnvironment: "V3", builder: "dockerfile", dockerfilePath: "Dockerfile" },
    healthcheck: "/health",
    healthcheckTimeout: 120,
    replicas: { "asia-southeast1-eqsg3a": 1 },
    domains: ["pokerthon.studioliq.com"],
  });

  return project("pokerthon", {
    variables: { managed: false },
    resources: [pokerthon],
  });
});
