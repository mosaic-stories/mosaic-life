import { Construct } from 'constructs';

/**
 * Returns the EKS cluster OIDC provider id (the hex suffix of the cluster's
 * `oidc.eks.<region>.amazonaws.com/id/<id>` issuer URL), read from the CDK
 * context key `eksOidcId`.
 *
 * Only call this on code paths that actually create IRSA roles (eksRoles=true,
 * or the legacy Aurora/Neptune/LiteLLM stacks). A new EKS cluster has a new id:
 * pass `-c eksOidcId=<id>` or add it to cdk.json. See infra/EKS-RETURN.md.
 */
export function requireEksOidcId(scope: Construct): string {
  const id = scope.node.tryGetContext('eksOidcId');
  if (typeof id !== 'string' || id.trim() === '') {
    throw new Error(
      'CDK context "eksOidcId" is required for EKS/IRSA roles but is not set. ' +
        'Pass -c eksOidcId=<EKS cluster OIDC id> (or add it to cdk.json). See infra/EKS-RETURN.md.'
    );
  }
  return id.trim();
}
