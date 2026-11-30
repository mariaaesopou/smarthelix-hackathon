import {Link} from "react-router";
import {Icon} from "../components/ui";

export default function NotFoundPage() {
    return (
        <section className="container-narrow">
            <div className="card state-card">
                <div className="state-icon">
                    <Icon path="M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM16.2 7.8l-2.1 6.3-6.3 2.1 2.1-6.3z" size={26} />
                </div>
                <h2>Page not found</h2>
                <p>This address does not exist. It may be mistyped, or the page was moved.</p>
                <div className="state-actions">
                    <Link to="/" className="btn btn-outline">
                        Go to search
                    </Link>
                </div>
            </div>
        </section>
    );
}
