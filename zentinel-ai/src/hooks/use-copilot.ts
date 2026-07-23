import { useMutation } from "@tanstack/react-query";
import { copilotRepository, type CopilotAskRequest } from "@/lib/repositories/copilot-repository";

export function useCopilot() {
  return useMutation({
    mutationFn: (body: CopilotAskRequest) => copilotRepository.ask(body),
  });
}
