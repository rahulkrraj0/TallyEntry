"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";

import { useSession, useUpdateProfile } from "./api";
import { FormError } from "./form-error";
import { FormField } from "./form-field";

const profileSchema = z.object({
  full_name: z.string().trim().min(1, "Enter your name").max(255),
  contact_phone: z.string().trim().refine((value) => {
    if (!value) return true;
    const digits = value.replace(/\D/g, "");
    return digits.length >= 10 && digits.length <= 15;
  }, "Enter a valid contact number with 10 to 15 digits"),
});
type ProfileValues = z.infer<typeof profileSchema>;

export function ProfileView() {
  const session = useSession();
  const updateProfile = useUpdateProfile();
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isDirty },
  } = useForm<ProfileValues>({
    resolver: zodResolver(profileSchema),
    defaultValues: { full_name: "", contact_phone: "" },
  });

  useEffect(() => {
    if (session.data) {
      reset({
        full_name: session.data.user.full_name,
        contact_phone: session.data.user.contact_phone ?? "",
      });
    }
  }, [session.data, reset]);

  if (session.isPending) return <Skeleton className="h-64" />;
  if (session.isError) return <ErrorState error={session.error} />;

  return (
    <>
      <PageHeader title="My profile" description="Update the name and contact number shown to your organization administrators." />
      <Card className="max-w-2xl">
        <CardHeader>
          <CardTitle>Profile details</CardTitle>
          <CardDescription>Your sign-in email cannot be changed here.</CardDescription>
        </CardHeader>
        <CardContent>
          <form
            noValidate
            className="space-y-4"
            onSubmit={handleSubmit((values) => updateProfile.mutate({
              full_name: values.full_name.trim(),
              contact_phone: values.contact_phone.trim() || null,
            }))}
          >
            <FormField id="profile-name" label="Full name" error={errors.full_name?.message}>
              <Input id="profile-name" autoComplete="name" {...register("full_name")} />
            </FormField>
            <FormField id="profile-email" label="Sign-in email">
              <Input id="profile-email" type="email" value={session.data.user.email} readOnly />
            </FormField>
            <FormField id="profile-phone" label="Mobile number" error={errors.contact_phone?.message} hint="Optional. Use 10 to 15 digits, including country code if needed.">
              <Input id="profile-phone" type="tel" autoComplete="tel" {...register("contact_phone")} />
            </FormField>
            <FormError error={updateProfile.error} />
            {updateProfile.isSuccess ? <p role="status" className="text-sm text-success">Profile updated.</p> : null}
            <Button type="submit" disabled={updateProfile.isPending || !isDirty}>
              {updateProfile.isPending ? "Saving…" : "Save profile"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </>
  );
}
