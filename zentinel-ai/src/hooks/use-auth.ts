import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { authRepository, type Credentials } from "@/lib/repositories/auth-repository";

export function useMe() {
  return useQuery({
    queryKey: ["auth", "me"],
    queryFn: authRepository.me,
    staleTime: Infinity,
    retry: false,
    throwOnError: false,
  });
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (creds: Credentials) => authRepository.login(creds),
    onSuccess: (me) => qc.setQueryData(["auth", "me"], me),
  });
}

export function useRegister() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (creds: Credentials) => authRepository.register(creds),
    onSuccess: (me) => qc.setQueryData(["auth", "me"], me),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => authRepository.logout(),
    onSuccess: () => qc.setQueryData(["auth", "me"], null),
  });
}
