"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { registerSchema, type RegisterValues } from "@/lib/auth/validation";

import { useRegister } from "./api";
import { AuthCard } from "./auth-card";
import { FormError } from "./form-error";
import { FormField } from "./form-field";

export function RegisterForm() {
  const router = useRouter();
  const registerAccount = useRegister();
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<RegisterValues>({ resolver: zodResolver(registerSchema) });

  return (
    <AuthCard
      title="Create your TallyEntry account"
      description="You will be the owner of the organization you create."
      footer={
        <>
          Already have an account?{" "}
          <Link href="/login" className="font-medium text-primary hover:underline">
            Sign in
          </Link>
        </>
      }
    >
      <form
        noValidate
        className="space-y-4"
        onSubmit={handleSubmit((v) =>
          registerAccount.mutate(
            { full_name: v.full_name, organization_name: v.organization_name, email: v.email, contact_phone: v.contact_phone, password: v.password, referral_code: v.referral_code || undefined },
            { onSuccess: () => router.replace("/companies") },
          ),
        )}
      >
        <FormField id="full_name" label="Your name" error={errors.full_name?.message}>
          <Input id="full_name" autoComplete="name" autoFocus aria-invalid={!!errors.full_name} {...register("full_name")} />
        </FormField>
        <FormField id="organization_name" label="Company or firm name" error={errors.organization_name?.message}>
          <Input id="organization_name" autoComplete="organization" aria-invalid={!!errors.organization_name} {...register("organization_name")} />
        </FormField>
        <FormField id="email" label="Work email" error={errors.email?.message}>
          <Input id="email" type="email" autoComplete="email" aria-invalid={!!errors.email} {...register("email")} />
        </FormField>
        <FormField id="contact_phone" label="Mobile number" error={errors.contact_phone?.message} hint="Required. Include country code if needed.">
          <Input id="contact_phone" type="tel" autoComplete="tel" aria-invalid={!!errors.contact_phone} {...register("contact_phone")} />
        </FormField>
        <FormField id="referral_code" label="Referral code (optional)" error={errors.referral_code?.message} hint="Enter the 6-character code from another TallyEntry organization.">
          <Input id="referral_code" autoComplete="off" maxLength={6} placeholder="ABC123" aria-invalid={!!errors.referral_code} {...register("referral_code")} />
        </FormField>
        <FormField id="password" label="Password" error={errors.password?.message} hint="At least 10 characters with upper and lower case letters and a number.">
          <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!errors.password} {...register("password")} />
        </FormField>
        <FormField id="confirm_password" label="Confirm password" error={errors.confirm_password?.message}>
          <Input id="confirm_password" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm_password} {...register("confirm_password")} />
        </FormField>
        <FormError error={registerAccount.error} />
        <Button type="submit" className="w-full" disabled={registerAccount.isPending}>
          {registerAccount.isPending ? "Creating account…" : "Create account"}
        </Button>
      </form>
    </AuthCard>
  );
}
