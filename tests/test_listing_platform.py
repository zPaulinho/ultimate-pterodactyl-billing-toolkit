"""Tests for Generation 4 Module F — Minecraft Server Listing Platform.

Tests listing management, voting, reviews, featured/sponsored listings,
moderation, and API key management.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from listing_platform import (
    APIKeyManager,
    FeaturedListingManager,
    ListingManager,
    ListingStatus,
    ListingTier,
    ModerationManager,
    ReviewManager,
    ServerListing,
    VoteManager,
    VoteStatus,
)
from core.exceptions import ValidationError


def test_listing_creation() -> None:
    mgr = ListingManager()
    listing = mgr.create_listing(
        listing_id="L1",
        owner_id="O1",
        server_name="My Server",
        description="A great Minecraft server",
        server_address="play.myserver.com",
        server_port=25565,
        server_edition="java",
        category="survival",
        tags=["survival", "pvp"],
        country="US",
        language="en",
    )
    assert listing.listing_id == "L1"
    assert listing.owner_id == "O1"
    assert listing.server_name == "My Server"
    assert listing.status == ListingStatus.pending
    assert listing.tier == ListingTier.free
    assert listing.vote_count == 0
    assert listing.view_count == 0


def test_listing_duplicate_id() -> None:
    mgr = ListingManager()
    mgr.create_listing(
        listing_id="L1",
        owner_id="O1",
        server_name="Server 1",
        description="Desc",
        server_address="addr1",
        server_port=25565,
        server_edition="java",
        category="survival",
    )
    with pytest.raises(ValidationError):
        mgr.create_listing(
            listing_id="L1",
            owner_id="O2",
            server_name="Server 2",
            description="Desc",
            server_address="addr2",
            server_port=25566,
            server_edition="java",
            category="creative",
        )


def test_listing_list_and_filter() -> None:
    mgr = ListingManager()
    mgr.create_listing(
        listing_id="L1",
        owner_id="O1",
        server_name="Server 1",
        description="Survival server",
        server_address="s1.example.com",
        server_port=25565,
        server_edition="java",
        category="survival",
        tags=["survival", "pvp"],
    )
    mgr._listings["L1"].status = ListingStatus.active
    mgr._listings["L1"].vote_count = 100
    mgr.create_listing(
        listing_id="L2",
        owner_id="O2",
        server_name="Server 2",
        description="Creative server",
        server_address="s2.example.com",
        server_port=25566,
        server_edition="java",
        category="creative",
        tags=["creative"],
    )
    mgr._listings["L2"].status = ListingStatus.active
    mgr._listings["L2"].vote_count = 50
    # List all active
    all_listings = mgr.list_listings()
    assert len(all_listings) == 2
    # Filter by category
    survival_listings = mgr.list_listings(category="survival")
    assert len(survival_listings) == 1
    assert survival_listings[0].listing_id == "L1"
    # Filter by tag
    pvp_listings = mgr.list_listings(tag="pvp")
    assert len(pvp_listings) == 1
    assert pvp_listings[0].listing_id == "L1"
    # Sort by votes
    sorted_listings = mgr.list_listings(sort_by="votes")
    assert sorted_listings[0].listing_id == "L1"  # 100 votes > 50 votes


def test_listing_update_and_delete() -> None:
    mgr = ListingManager()
    mgr.create_listing(
        listing_id="L1",
        owner_id="O1",
        server_name="Server 1",
        description="Original",
        server_address="s1.example.com",
        server_port=25565,
        server_edition="java",
        category="survival",
    )
    # Update
    updated = mgr.update_listing(
        "L1", "O1", server_name="Updated Name", description="Updated desc"
    )
    assert updated.server_name == "Updated Name"
    assert updated.description == "Updated desc"
    # Delete
    assert mgr.delete_listing("L1", "O1") is True
    assert mgr.get_listing("L1") is None
    # Delete non-existent
    assert mgr.delete_listing("L1", "O1") is False
    # Delete wrong owner
    mgr.create_listing(
        listing_id="L2",
        owner_id="O2",
        server_name="Server 2",
        description="Desc",
        server_address="s2.example.com",
        server_port=25566,
        server_edition="java",
        category="survival",
    )
    assert mgr.delete_listing("L2", "O1") is False  # Wrong owner


def test_vote_manager() -> None:
    vm = VoteManager()
    # Record votes
    v1 = vm.record_vote("V1", "L1", "192.168.1.1", voter_id="U1")
    v2 = vm.record_vote("V2", "L1", "192.168.1.2", voter_id="U2")
    assert v1.status == VoteStatus.valid
    assert v2.status == VoteStatus.valid
    # Get votes for listing
    votes = vm.get_votes_for_listing("L1")
    assert len(votes) == 2
    # Get valid vote count
    assert vm.get_valid_vote_count("L1") == 2
    # Cooldown check
    can_vote, reason = vm.can_vote("U1", "192.168.1.1")
    assert can_vote is False  # Just voted
    assert reason == "cooldown"
    # Different voter can vote
    can_vote2, _ = vm.can_vote("U3", "192.168.1.3")
    assert can_vote2 is True


def test_review_manager() -> None:
    rm = ReviewManager()
    # Add review
    r1 = rm.add_review(
        review_id="R1",
        listing_id="L1",
        reviewer_id="U1",
        rating=5,
        title="Great server",
        content="Love this server!",
        auto_approve=True,
    )
    assert r1.rating == 5
    assert r1.is_approved is True
    # Add unapproved review
    r2 = rm.add_review(
        review_id="R2",
        listing_id="L1",
        reviewer_id="U2",
        rating=1,
        title="Bad",
        content="Terrible",
        auto_approve=False,
    )
    assert r2.is_approved is False
    # Get approved reviews
    reviews = rm.get_reviews_for_listing("L1", approved_only=True)
    assert len(reviews) == 1
    assert reviews[0].review_id == "R1"
    # Get all reviews
    all_reviews = rm.get_reviews_for_listing("L1", approved_only=False)
    assert len(all_reviews) == 2
    # Approve review
    assert rm.approve_review("R2") is True
    assert rm._reviews["R2"].is_approved is True
    # Calculate average rating
    avg = rm.calculate_avg_rating("L1")
    assert avg == 3.0  # (5 + 1) / 2


def test_featured_listing_manager() -> None:
    fm = FeaturedListingManager()
    # Set featured
    expiry = fm.set_featured("L1", duration_hours=24)
    assert fm.is_featured("L1") is True
    # Expire
    fm._featured["L1"] = datetime.now(timezone.utc) - timedelta(hours=1)
    assert fm.is_featured("L1") is False
    # Sponsored
    fm.set_sponsored("L2", duration_hours=48)
    assert fm.is_sponsored("L2") is True


def test_moderation_manager() -> None:
    mm = ModerationManager()
    # Create report
    report = mm.create_report(
        report_id="R1",
        reporter_id="U1",
        listing_id="L1",
        review_id=None,
        reason="Inappropriate content",
        description="Server description contains offensive language",
    )
    assert report.report_id == "R1"
    assert report.status == "open"
    # Resolve
    assert mm.resolve_report("R1", "Verified and removed content") is True
    assert mm._reports["R1"].status == "resolved"
    assert mm._reports["R1"].resolution_note == "Verified and removed content"
    # Get reports by status
    open_reports = mm.get_reports_by_status("open")
    assert len(open_reports) == 0
    resolved_reports = mm.get_reports_by_status("resolved")
    assert len(resolved_reports) == 1


def test_api_key_manager() -> None:
    akm = APIKeyManager()
    # Create key
    key_id = akm.create_key("key1", "O1", rate_limit_per_hour=100)
    assert akm.validate_key("key1") is True
    assert akm.validate_key("nonexistent") is False
    # Rate limit
    for i in range(100):
        assert akm.check_rate_limit("key1") is True
    assert akm.check_rate_limit("key1") is False  # Rate limited


def test_server_listing_properties() -> None:
    listing = ServerListing(
        listing_id="L1",
        owner_id="O1",
        server_name="Test",
        description="Desc",
        server_address="addr",
        server_port=25565,
        server_edition="java",
        category="survival",
    )
    # Not featured initially
    assert listing.is_featured_active is False
    assert listing.is_sponsored_active is False
    # Set featured
    listing.featured_until = (
        datetime.now(timezone.utc) + timedelta(hours=24)
    ).isoformat()
    assert listing.is_featured_active is True
    # Expired
    listing.featured_until = (
        datetime.now(timezone.utc) - timedelta(hours=1)
    ).isoformat()
    assert listing.is_featured_active is False


def test_vote_status_enum() -> None:
    assert VoteStatus.valid == "valid"
    assert VoteStatus.invalid == "invalid"
    assert VoteStatus.duplicate == "duplicate"
    assert VoteStatus.blocked == "blocked"


def test_listing_tier_enum() -> None:
    assert ListingTier.free == "free"
    assert ListingTier.featured == "featured"
    assert ListingTier.sponsored == "sponsored"
    assert ListingTier.premium == "premium"


def test_listing_status_enum() -> None:
    assert ListingStatus.active == "active"
    assert ListingStatus.pending == "pending"
    assert ListingStatus.suspended == "suspended"
    assert ListingStatus.rejected == "rejected"
