import { useMutation } from "@tanstack/react-query";
import { copilotRepository } from "@/lib/repositories/copilot-repository";

export function useCopilot() {
  return useMutation({
    mutationFn: (question: string) => copilotRepository.ask(question),
  });
}
