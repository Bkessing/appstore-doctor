"""appstore-doctor — diagnose why an iOS app will not ship.

Read-only. Nothing is written to your App Store Connect account and no
credentials leave this machine.
"""

import argparse
import sys

from .report import Report
from .checks import signing, listing, readiness, certificates, project, surfaces
from .asc import Client, MissingCredentials, ASCError

VERSION = "0.1.0"

EPILOG = """
examples:
  appstore-doctor                              local signing checks only
  appstore-doctor --bundle com.acme.app        add App Store Connect checks
  appstore-doctor --app-id 1234567890 --json   machine-readable output
  appstore-doctor --bundle com.acme.app --presubmit
                                               the gate before a submit for review:
                                               App Store Connect checks only, exit 1
                                               on anything that would block it

presubmit mode (what a submit lane runs first):
  Skips the local signing, certificate and surfaces checks (they do not decide
  whether a submission goes through) and fails on: a first-of-its-kind product
  left out of the submission, an agreement error, an unanswered age-rating
  question, a locale with no privacy URL, a required screenshot size missing,
  no build attached. A name and subtitle sharing a word is a warning.
  With --project, it also fails when the app's analytics code sends data its
  privacy manifest does not declare (purchase events with no PurchaseHistory).
  --with-iaps says the submission carries every unapproved in-app purchase
  (ios-release-kit's submit_with_iaps), so those are not reported as left out.

credentials (App Store Connect checks only):
  ASC_KEY_ID          key id from App Store Connect > Users and Access > Integrations
  ASC_ISSUER_ID       issuer id from the same page
  ASC_KEY_FILEPATH    path to AuthKey_<KEY_ID>.p8
                      (defaults to ~/.appstoreconnect/private_keys/)

  The key is used locally to sign a request to Apple. It is never uploaded
  anywhere, and this tool only ever issues GET requests.
"""


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="appstore-doctor",
        description=__doc__.strip().splitlines()[0],
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--bundle", help="bundle identifier, e.g. com.acme.app")
    parser.add_argument("--app-id", help="numeric App Store id, if you know it")
    parser.add_argument("--project", metavar="DIR",
                        help="path to your Xcode project directory for local checks")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument("--local-only", action="store_true",
                        help="skip App Store Connect checks entirely")
    parser.add_argument("--presubmit", action="store_true",
                        help="pre-submit gate: App Store Connect checks only (see below)")
    parser.add_argument("--with-iaps", action="store_true",
                        help="with --presubmit: the submission carries every unapproved IAP")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--version", action="version", version=f"appstore-doctor {VERSION}")
    args = parser.parse_args(argv)

    report = Report()

    if args.presubmit and args.local_only:
        parser.error("--presubmit needs App Store Connect; drop --local-only")
    if args.presubmit and not (args.bundle or args.app_id):
        parser.error("--presubmit needs --bundle or --app-id")
    if args.with_iaps and not args.presubmit:
        parser.error("--with-iaps only applies with --presubmit")

    # Local signing checks never need credentials. A presubmit run skips them:
    # the build is already uploaded, and a locked keychain must not stop a submit.
    if not args.presubmit:
        signing.run(report, bundle_id=args.bundle)

    _asc = {"client": None, "app": None}

    if not args.local_only:
        if not (args.bundle or args.app_id):
            report.skip(
                "listing", "no --bundle or --app-id given, skipping App Store Connect checks",
                fix="Pass --bundle com.your.app to check availability, version state,\n"
                    "screenshots and subscription metadata.",
            )
        else:
            try:
                client = Client()
                if not args.presubmit:
                    certificates.run(report, client)
                app = client.find_app(bundle_id=args.bundle, app_id=args.app_id)
                if not app:
                    report.fail(
                        "listing.app",
                        f"no app matching {args.bundle or args.app_id} on this account",
                        fix="Check the bundle id, and that the API key belongs to the right team.",
                    )
                else:
                    _asc["client"], _asc["app"] = client, app
                    version = listing.run(report, client, app, presubmit=args.presubmit)
                    readiness.run(report, client, app, version, with_iaps=args.with_iaps,
                                  presubmit=args.presubmit)
                    if not args.presubmit:
                        surfaces.run(report, client, app)
            except MissingCredentials as err:
                # A gate that cannot look must not wave the submit through.
                (report.fail if args.presubmit else report.skip)(
                    "listing", "App Store Connect credentials not configured",
                    detail=str(err))
            except ASCError as err:
                report.fail("listing", "could not reach App Store Connect", detail=str(err))

    if args.project:
        project.run(report, args.project, client=_asc["client"], app=_asc["app"],
                    presubmit=args.presubmit)

    if args.json:
        print(report.to_json())
    else:
        report.render(color=not args.no_color)

    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())
