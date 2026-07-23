import { useMutation } from "@tanstack/react-query";
import { modelRepository, type ModelChatRequest } from "@/lib/repositories/model-repository";

export function useModelChat() {
  return useMutation({
    mutationFn: (body: ModelChatRequest) => modelRepository.chat(body),
  });
}

export function useModelUpload() {
  return useMutation({
    mutationFn: (file: File) => modelRepository.upload(file),
  });
}
