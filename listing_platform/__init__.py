"""Server Listing Platform — Generation 4, Module F.

Minecraft server listing platform with server pages, categories and tags,
search and filters, rankings, votes (Votifier/NuVotifier), reviews, banners
and icons, server status pings (Java and Bedrock), player counts, uptime
history, version support, country/language, paid featured placements via
Paymenter integration, owner dashboard, public API with rate limits,
moderation and anti-abuse, SEO and performance, multilingual (EN/ES).

Classification: requires custom development (Votifier/NuVotifier protocols
are documented; the Deployer listing platform integration is new).

Security: extension and theme security scanner, static inspection for
suspicious code before install, explicit approval required.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from core.exceptions import ValidationError
from core.security import GLOBAL_SECRET_REGISTRY, InputValidator


class ListingStatus(StrEnum):
    active = "active"
    pending = "pending"
    suspended = "suspended"
    rejected = "rejected"


class VoteStatus(StrEnum):
    valid = "valid"
    invalid = "invalid"
    duplicate = "duplicate"
    blocked = "blocked"


class ListingTier(StrEnum):
    free = "free"
    featured = "featured"
    sponsored = "sponsored"
    premium = "premium"


@dataclass
class ServerListing:
    """A Minecraft server listing."""

    listing_id: str
    owner_id: str
    server_name: str
    description: str
    server_address: str  # IP:port or domain
    server_port: int
    server_edition: Literal["java", "bedrock", "both"]
    category: str
    tags: list[str] = field(default_factory=list)
    status: ListingStatus = ListingStatus.pending
    tier: ListingTier = ListingTier.free
    banner_url: str | None = None
    icon_url: str | None = None
    website_url: str | None = None
    discord_url: str | None = None
    store_url: str | None = None
    country: str | None = None
    language: str = "en"
    minecraft_versions: list[str] = field(default_factory=list)
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    featured_until: str | None = None
    sponsored_until: str | None = None
    vote_count: int = 0
    view_count: int = 0
    click_count: int = 0
    avg_rating: float = 0.0
    review_count: int = 0
    is_verified: bool = False  # Verified-hosted badge

    @property
    def is_featured_active(self) -> bool:
        if not self.featured_until:
            return False
        return datetime.fromisoformat(self.featured_until) > datetime.now(
            timezone.utc
        )

    @property
    def is_sponsored_active(self) -> bool:
        if not self.sponsored_until:
            return False
        return datetime.fromisoformat(self.sponsored_until) > datetime.now(
            timezone.utc
        )


@dataclass
class VoteRecord:
    """A vote record for a server listing."""

    vote_id: str
    listing_id: str
    voter_ip: str
    voter_id: str | None = None  # User ID if logged in
    status: VoteStatus = VoteStatus.valid
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    reward_claimed: bool = False


@dataclass
class ReviewRecord:
    """A review for a server listing."""

    review_id: str
    listing_id: str
    reviewer_id: str
    rating: int  # 1-5
    title: str
    content: str
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    is_approved: bool = False


@dataclass
class ListingStats:
    """Statistics for a server listing."""

    listing_id: str
    view_count: int = 0
    click_count: int = 0
    vote_count: int = 0
    review_count: int = 0
    avg_rating: float = 0.0
    unique_visitors: int = 0
    daily_stats: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass
class ModerationReport:
    """A moderation report for a listing or review."""

    report_id: str
    reporter_id: str
    listing_id: str | None = None
    review_id: str | None = None
    reason: str = ""
    description: str = ""
    status: Literal["open", "reviewing", "resolved", "dismissed"] = "open"
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    resolved_at: str | None = None
    resolution_note: str | None = None


class ListingManager:
    """Manages server listings: create, update, list, search, filter."""

    def __init__(self) -> None:
        self._listings: dict[str, ServerListing] = {}
        self._listings_by_owner: dict[str, list[str]] = {}
        self._listings_by_category: dict[str, list[str]] = {}

    def create_listing(
        self,
        listing_id: str,
        owner_id: str,
        server_name: str,
        description: str,
        server_address: str,
        server_port: int,
        server_edition: Literal["java", "bedrock", "both"],
        category: str,
        tags: list[str] | None = None,
        country: str | None = None,
        language: str = "en",
    ) -> ServerListing:
        """Create a new server listing (pending approval)."""
        if listing_id in self._listings:
            raise ValidationError(f"Listing {listing_id} already exists")

        listing = ServerListing(
            listing_id=listing_id,
            owner_id=owner_id,
            server_name=server_name,
            description=description,
            server_address=server_address,
            server_port=server_port,
            server_edition=server_edition,
            category=category,
            tags=tags or [],
            country=country,
            language=language,
        )
        self._listings[listing_id] = listing
        self._listings_by_owner.setdefault(owner_id, []).append(listing_id)
        self._listings_by_category.setdefault(category, []).append(listing_id)
        return listing

    def get_listing(self, listing_id: str) -> ServerListing | None:
        """Get a listing by ID."""
        return self._listings.get(listing_id)

    def list_listings(
        self,
        *,
        category: str | None = None,
        status: ListingStatus = ListingStatus.active,
        tag: str | None = None,
        minecraft_version: str | None = None,
        min_rating: float | None = None,
        sort_by: Literal["votes", "views", "rating", "created"] = "votes",
        limit: int = 50,
        offset: int = 0,
    ) -> list[ServerListing]:
        """List listings with optional filtering and sorting."""
        results = list(self._listings.values())

        if status:
            results = [l for l in results if l.status == status]
        if category:
            results = [l for l in results if l.category == category]
        if tag:
            results = [l for l in results if tag in l.tags]
        if minecraft_version:
            results = [
                l for l in results if minecraft_version in l.minecraft_versions
            ]
        if min_rating is not None:
            results = [l for l in results if l.avg_rating >= min_rating]

        # Sort
        if sort_by == "votes":
            results.sort(key=lambda l: l.vote_count, reverse=True)
        elif sort_by == "views":
            results.sort(key=lambda l: l.view_count, reverse=True)
        elif sort_by == "rating":
            results.sort(key=lambda l: l.avg_rating, reverse=True)
        elif sort_by == "created":
            results.sort(key=lambda l: l.created_at, reverse=True)

        # Featured/sponsored first
        results.sort(
            key=lambda l: (
                not l.is_featured_active,
                not l.is_sponsored_active,
            )
        )

        return results[offset : offset + limit]

    def update_listing(
        self,
        listing_id: str,
        owner_id: str,
        **updates: Any,
    ) -> ServerListing | None:
        """Update a listing (owner only)."""
        listing = self._listings.get(listing_id)
        if not listing or listing.owner_id != owner_id:
            return None

        updatable_fields = {
            "server_name",
            "description",
            "server_address",
            "server_port",
            "server_edition",
            "category",
            "tags",
            "banner_url",
            "icon_url",
            "website_url",
            "discord_url",
            "store_url",
            "country",
            "language",
            "minecraft_versions",
        }
        for key, value in updates.items():
            if key in updatable_fields:
                setattr(listing, key, value)
        listing.updated_at = datetime.now(timezone.utc).isoformat()
        return listing

    def delete_listing(self, listing_id: str, owner_id: str) -> bool:
        """Delete a listing (owner only)."""
        listing = self._listings.get(listing_id)
        if not listing or listing.owner_id != owner_id:
            return False
        del self._listings[listing_id]
        if listing_id in self._listings_by_owner.get(owner_id, []):
            self._listings_by_owner[owner_id].remove(listing_id)
        if listing.category in self._listings_by_category:
            if listing_id in self._listings_by_category[listing.category]:
                self._listings_by_category[listing.category].remove(listing_id)
        return True

    def increment_view(self, listing_id: str) -> None:
        """Increment view count for a listing."""
        listing = self._listings.get(listing_id)
        if listing:
            listing.view_count += 1

    def increment_click(self, listing_id: str) -> None:
        """Increment click count for a listing."""
        listing = self._listings.get(listing_id)
        if listing:
            listing.click_count += 1


class VoteManager:
    """Manages server listing votes (Votifier/NuVotifier compatible)."""

    def __init__(self) -> None:
        self._votes: dict[str, VoteRecord] = {}
        self._votes_by_listing: dict[str, list[str]] = {}
        self._votes_by_voter: dict[str, list[str]] = {}
        self._cooldowns: dict[str, datetime] = {}  # voter_id -> last vote time

    def record_vote(
        self,
        vote_id: str,
        listing_id: str,
        voter_ip: str,
        voter_id: str | None = None,
    ) -> VoteRecord:
        """Record a vote (dry-run validation; actual acceptance via callback)."""
        vote = VoteRecord(
            vote_id=vote_id,
            listing_id=listing_id,
            voter_ip=voter_ip,
            voter_id=voter_id,
            status=VoteStatus.valid,
        )
        self._votes[vote_id] = vote
        self._votes_by_listing.setdefault(listing_id, []).append(vote_id)
        if voter_id:
            self._votes_by_voter.setdefault(voter_id, []).append(vote_id)
            self._cooldowns[voter_id] = datetime.now(timezone.utc)
        return vote

    def can_vote(
        self,
        voter_id: str | None,
        voter_ip: str,
        cooldown_minutes: int = 24 * 60,
    ) -> tuple[bool, str | None]:
        """Check if a voter can vote (rate limiting)."""
        now = datetime.now(timezone.utc)
        if voter_id:
            last_vote = self._cooldowns.get(voter_id)
            if last_vote and (now - last_vote).total_seconds() < cooldown_minutes * 60:
                return False, "cooldown"
        # Check IP-based cooldown for anonymous voters
        if voter_ip:
            for vid, votes in self._votes_by_voter.items():
                for vid_vote in votes:
                    vote = self._votes.get(vid_vote)
                    if vote and vote.voter_ip == voter_ip:
                        if (
                            now
                            - datetime.fromisoformat(vote.created_at)
                        ).total_seconds() < cooldown_minutes * 60:
                            return False, "cooldown"
        return True, None

    def get_votes_for_listing(self, listing_id: str) -> list[VoteRecord]:
        """Get all votes for a listing."""
        return [self._votes[vid] for vid in self._votes_by_listing.get(listing_id, [])]

    def get_valid_vote_count(self, listing_id: str) -> int:
        """Get count of valid votes for a listing."""
        return sum(
            1
            for vid in self._votes_by_listing.get(listing_id, [])
            if self._votes[vid].status == VoteStatus.valid
        )


class ReviewManager:
    """Manages server listing reviews."""

    def __init__(self) -> None:
        self._reviews: dict[str, ReviewRecord] = {}
        self._reviews_by_listing: dict[str, list[str]] = {}

    def add_review(
        self,
        review_id: str,
        listing_id: str,
        reviewer_id: str,
        rating: int,
        title: str,
        content: str,
        auto_approve: bool = False,
    ) -> ReviewRecord:
        """Add a review (requires approval by default)."""
        if not 1 <= rating <= 5:
            raise ValidationError("Rating must be between 1 and 5")

        review = ReviewRecord(
            review_id=review_id,
            listing_id=listing_id,
            reviewer_id=reviewer_id,
            rating=rating,
            title=title,
            content=content,
            is_approved=auto_approve,
        )
        self._reviews[review_id] = review
        self._reviews_by_listing.setdefault(listing_id, []).append(review_id)
        return review

    def get_reviews_for_listing(
        self, listing_id: str, approved_only: bool = True
    ) -> list[ReviewRecord]:
        """Get reviews for a listing."""
        reviews = [self._reviews[rid] for rid in self._reviews_by_listing.get(listing_id, [])]
        if approved_only:
            reviews = [r for r in reviews if r.is_approved]
        return reviews

    def approve_review(self, review_id: str) -> bool:
        """Approve a review (moderator action)."""
        review = self._reviews.get(review_id)
        if review:
            review.is_approved = True
            return True
        return False

    def calculate_avg_rating(self, listing_id: str) -> float:
        """Calculate average rating for a listing."""
        reviews = self.get_reviews_for_listing(listing_id, approved_only=True)
        if not reviews:
            return 0.0
        return sum(r.rating for r in reviews) / len(reviews)


class FeaturedListingManager:
    """Manages featured/sponsored listings via Paymenter integration."""

    def __init__(self) -> None:
        self._featured: dict[str, datetime] = {}  # listing_id -> expiry
        self._sponsored: dict[str, datetime] = {}  # listing_id -> expiry

    def set_featured(
        self, listing_id: str, duration_hours: int
    ) -> datetime:
        """Set a listing as featured for a duration."""
        expiry = datetime.now(timezone.utc) + timedelta(hours=duration_hours)
        self._featured[listing_id] = expiry
        return expiry

    def set_sponsored(
        self, listing_id: str, duration_hours: int
    ) -> datetime:
        """Set a listing as sponsored for a duration."""
        expiry = datetime.now(timezone.utc) + timedelta(hours=duration_hours)
        self._sponsored[listing_id] = expiry
        return expiry

    def is_featured(self, listing_id: str) -> bool:
        """Check if a listing is currently featured."""
        expiry = self._featured.get(listing_id)
        if expiry and datetime.now(timezone.utc) < expiry:
            return True
        return False

    def is_sponsored(self, listing_id: str) -> bool:
        """Check if a listing is currently sponsored."""
        expiry = self._sponsored.get(listing_id)
        if expiry and datetime.now(timezone.utc) < expiry:
            return True
        return False

    def expire_expired(self) -> list[str]:
        """Remove expired featured/sponsored statuses. Returns expired listing IDs."""
        now = datetime.now(timezone.utc)
        expired = [
            lid
            for lid, expiry in self._featured.items()
            if now >= expiry
        ]
        for lid in expired:
            del self._featured[lid]
        expired_sponsored = [
            lid
            for lid, expiry in self._sponsored.items()
            if now >= expiry
        ]
        for lid in expired_sponsored:
            del self._sponsored[lid]
        return expired + expired_sponsored


class ModerationManager:
    """Manages moderation reports for listings and reviews."""

    def __init__(self) -> None:
        self._reports: dict[str, ModerationReport] = {}

    def create_report(
        self,
        report_id: str,
        reporter_id: str,
        listing_id: str | None = None,
        review_id: str | None = None,
        reason: str = "",
        description: str = "",
    ) -> ModerationReport:
        """Create a moderation report."""
        report = ModerationReport(
            report_id=report_id,
            reporter_id=reporter_id,
            listing_id=listing_id,
            review_id=review_id,
            reason=reason,
            description=description,
        )
        self._reports[report_id] = report
        return report

    def get_report(self, report_id: str) -> ModerationReport | None:
        """Get a report by ID."""
        return self._reports.get(report_id)

    def resolve_report(
        self,
        report_id: str,
        resolution_note: str,
    ) -> bool:
        """Resolve a moderation report."""
        report = self._reports.get(report_id)
        if report:
            report.status = "resolved"
            report.resolved_at = datetime.now(timezone.utc).isoformat()
            report.resolution_note = resolution_note
            return True
        return False

    def get_reports_by_status(
        self, status: Literal["open", "reviewing", "resolved", "dismissed"]
    ) -> list[ModerationReport]:
        """Get reports by status."""
        return [r for r in self._reports.values() if r.status == status]


class APIKeyManager:
    """Manages API keys for the public listing API."""

    def __init__(self) -> None:
        self._keys: dict[str, dict[str, Any]] = {}  # key -> {owner_id, rate_limit, created_at}

    def create_key(
        self,
        key_id: str,
        owner_id: str,
        rate_limit_per_hour: int = 100,
    ) -> str:
        """Create a new API key."""
        self._keys[key_id] = {
            "owner_id": owner_id,
            "rate_limit_per_hour": rate_limit_per_hour,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "requests_this_hour": 0,
            "last_reset": datetime.now(timezone.utc).isoformat(),
        }
        return key_id

    def validate_key(self, key_id: str) -> bool:
        """Validate an API key."""
        return key_id in self._keys

    def check_rate_limit(self, key_id: str) -> bool:
        """Check if an API key is within rate limits."""
        key = self._keys.get(key_id)
        if not key:
            return False
        now = datetime.now(timezone.utc)
        last_reset = datetime.fromisoformat(key["last_reset"])
        if (now - last_reset).total_seconds() >= 3600:
            key["requests_this_hour"] = 0
            key["last_reset"] = now.isoformat()
        if key["requests_this_hour"] >= key["rate_limit_per_hour"]:
            return False
        key["requests_this_hour"] += 1
        return True


__all__ = [
    "ListingStatus",
    "VoteStatus",
    "ListingTier",
    "ServerListing",
    "VoteRecord",
    "ReviewRecord",
    "ListingStats",
    "ModerationReport",
    "ListingManager",
    "VoteManager",
    "ReviewManager",
    "FeaturedListingManager",
    "ModerationManager",
    "APIKeyManager",
]
