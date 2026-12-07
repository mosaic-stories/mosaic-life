import { Link } from 'react-router-dom';
import {
  PRIVACY_CONTACT_EMAIL,
  PRIVACY_REQUESTS_PATH,
  PRIVACY_REQUEST_CHOICES,
  PRIVACY_REQUEST_PROCESS,
  TELLER_HELP_SUMMARY,
} from './privacyRequestCopy';

/**
 * Help text for the "Told by" control. Names the remedies a person has when
 * their name or words are in a story, and points to the public privacy
 * contact. Safe to render anywhere inside a router.
 */
export default function TellerPrivacyHelp({ className }: { className?: string }) {
  return (
    <div className={className} data-testid="teller-privacy-help">
      <p className="text-sm text-neutral-700 leading-relaxed">{TELLER_HELP_SUMMARY}</p>
      <ul className="mt-2 space-y-1 text-sm text-neutral-700">
        {PRIVACY_REQUEST_CHOICES.map((choice) => (
          <li key={choice.id}>{choice.title}</li>
        ))}
      </ul>
      <p className="mt-2 text-sm text-neutral-600 leading-relaxed">
        {PRIVACY_REQUEST_PROCESS[0]} {PRIVACY_REQUEST_PROCESS[3]}
      </p>
      <p className="mt-2 text-sm">
        <Link to={PRIVACY_REQUESTS_PATH} className="text-theme-primary hover:underline">
          How to ask
        </Link>
        {' · '}
        <a href={`mailto:${PRIVACY_CONTACT_EMAIL}`} className="text-theme-primary hover:underline">
          {PRIVACY_CONTACT_EMAIL}
        </a>
      </p>
    </div>
  );
}
