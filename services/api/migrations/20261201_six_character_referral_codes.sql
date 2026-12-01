-- Replace existing referral codes with unique six-character alphanumeric codes.
-- Referred organizations retain their referral relationship by organization ID.
DO $$
DECLARE
    subscription_id UUID;
    candidate TEXT;
    alphabet CONSTANT TEXT := 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';
    i INTEGER;
BEGIN
    FOR subscription_id IN
        SELECT id FROM organization_subscriptions ORDER BY id
    LOOP
        LOOP
            candidate := '';
            FOR i IN 1..6 LOOP
                candidate := candidate || substr(alphabet, floor(random() * length(alphabet))::INTEGER + 1, 1);
            END LOOP;

            EXIT WHEN NOT EXISTS (
                SELECT 1
                FROM organization_subscriptions
                WHERE referral_code = candidate AND id <> subscription_id
            );
        END LOOP;

        UPDATE organization_subscriptions
        SET referral_code = candidate
        WHERE id = subscription_id;
    END LOOP;
END
$$;
